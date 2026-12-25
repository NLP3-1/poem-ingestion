from zipfile import ZIP_DEFLATED, ZipFile

import pytest

from ingest import IngestService, extract_poems_from_file
from ingest.models import (
    ArchiveLimits,
    Document,
    ExtractionResult,
    Fb2Section,
    Line,
    Message,
    Poem,
    ReadResult,
    SourceFormat,
    SourceRef,
    Status,
)
from ingest.ports import ReadError


_WORD = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_DOCX_BODY = f'<w:document xmlns:w="{_WORD}"><w:body><w:p/></w:body></w:document>'
_DOCX_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"
_FB2 = b'<FictionBook xmlns="http://www.gribuser.ru/xml/fictionbook/2.0"><body><section/></body></FictionBook>'


def write_docx(
    path,
    main_xml=_DOCX_BODY,
    *,
    part="word/document.xml",
    target=None,
    use_default=False,
    content_type=_DOCX_TYPE,
):
    if use_default:
        main_declaration = f'<Default Extension="xml" ContentType="{content_type}"/>'
    else:
        main_declaration = (
            '<Default Extension="xml" ContentType="application/xml"/>\n'
            f'<Override PartName="/{part}" ContentType="{content_type}"/>'
        )
    with ZipFile(path, "w", ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", f"""
          <Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
            <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
            {main_declaration}
          </Types>
        """)
        archive.writestr("_rels/.rels", f"""
          <Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
            <Relationship Id="rId1" Target="{target or part}"
              Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument"/>
          </Relationships>
        """)
        archive.writestr(part, main_xml)


def unreachable(*_args):
    pytest.fail("Валидатор пропустил входные данные к обработчику")


def test_docx_routes_reader_then_detector_and_propagates_warnings(tmp_path):
    path = tmp_path / "poem.DOCX"
    write_docx(path)
    events = []
    calls = []
    line = Line(SourceRef(SourceFormat.DOCX, "table1:column2", 1, 1), "Свет ложится на порог.")
    document = Document("poem.docx", SourceFormat.DOCX, [line])
    warning = Message("partial_read", "Прочитана часть документа.")

    def read_docx(received_path):
        calls.append(("reader", received_path))
        return ReadResult(document=document, warnings=[warning])

    def detector(received_doc):
        calls.append(("detector", received_doc))
        return [Poem(line.source, [[line]])]

    result = IngestService(read_docx=read_docx, detector=detector, record_event=events.append).extract_poems_from_file(path)

    assert calls == [("reader", path), ("detector", document)]
    assert result.status == Status.OK
    assert result.poems[0].stanzas == [[line]]
    assert result.warnings == [warning]
    assert events[-1].warnings == (warning,)


def test_docx_reader_error_is_preserved_without_calling_detector(tmp_path):
    path = tmp_path / "poem.docx"
    write_docx(path)
    diagnostic = Message("reader_error", "Загрузите исправную копию документа.")
    service = IngestService(read_docx=lambda _: ReadResult(errors=[diagnostic]), detector=unreachable)

    result = service.extract_poems_from_file(path)

    assert result.status == Status.ERROR
    assert result.errors == [diagnostic]


@pytest.mark.parametrize(
    ("target", "use_default"), [("./text/manuscript.xml", False), ("/text/manuscript.xml", True)]
)
def test_docx_main_part_is_resolved_from_package_relationship(tmp_path, target, use_default):
    path = tmp_path / "poem.docx"
    write_docx(path, part="text/manuscript.xml", target=target, use_default=use_default)
    received = []

    def read_docx(received_path):
        received.append(received_path)
        return ReadResult(document=Document("poem.docx", SourceFormat.DOCX, []))

    result = IngestService(read_docx=read_docx).extract_poems_from_file(path)

    assert result.status == Status.OK
    assert received == [path]


def test_rejected_content_type_of_the_main_docx_part(tmp_path):
    path = tmp_path / "wrong.docx"
    write_docx(path, part="text/manuscript.xml", content_type="application/xml")

    result = IngestService(read_docx=unreachable).extract_poems_from_file(path)

    assert result.status == Status.ERROR
    assert result.errors[0].code == "invalid_docx"


@pytest.mark.parametrize("main_xml", [
    "<FictionBook/>",
    f'<w:document xmlns:w="{_WORD}"><w:body/>',
    f'<w:document xmlns:w="{_WORD}"/>',
])
def test_wrong_docx_xml_is_rejected_before_reader(tmp_path, main_xml):
    path = tmp_path / "broken.docx"
    write_docx(path, main_xml)

    result = IngestService(read_docx=unreachable).extract_poems_from_file(path)

    assert result.status == Status.ERROR
    assert result.errors[0].code == "invalid_docx"
    assert "исправную копию" in result.errors[0].text


@pytest.mark.parametrize("suffix", [".FB2", ".fb2.ZIP"])
def test_fb2_routes_ordered_sections_with_limits_and_detector(tmp_path, suffix):
    path = tmp_path / f"book{suffix}"
    if suffix.lower().endswith(".zip"):
        with ZipFile(path, "w", ZIP_DEFLATED) as archive:
            archive.writestr("library/book.FB2", _FB2)
            archive.writestr("library/info.txt", "Примечания")
    else:
        path.write_bytes(_FB2)
    limits = ArchiveLimits(512, 1024)
    line = Line(SourceRef(SourceFormat.FB2, "body/2", 1, 1), "Сад укрылся между строк.")
    calls = []

    def reader(received_path, received_limits):
        assert received_path == path
        assert received_limits is limits
        yield Fb2Section("body/1", 1, [])
        yield Fb2Section("body/2", 2, [line])

    def detector(document):
        if document.lines:
            return [Poem(line.source, [document.lines])]
        return []

    def extract_fb2(sections, find_poems):
        assert find_poems is detector
        poems = []
        for section in sections:
            calls.append((section.section_id, section.order))
            poems.extend(find_poems(Document("book.fb2", SourceFormat.FB2, section.lines)))
        return ExtractionResult(Status.OK, poems)

    service = IngestService(limits=limits, read_fb2=reader, extract_fb2=extract_fb2, detector=detector)
    result = service.extract_poems_from_file(path)

    assert calls == [("body/1", 1), ("body/2", 2)]
    assert result.status == Status.OK
    (poem,) = result.poems
    assert poem.stanzas == [[line]]


@pytest.mark.parametrize("members", [[], ["a.fb2", "b.fb2"]])
def test_fb2_archive_requires_exactly_one_book(tmp_path, members):
    path = tmp_path / "book.fb2.zip"
    with ZipFile(path, "w", ZIP_DEFLATED) as archive:
        archive.writestr("notes.txt", "Содержимое архива")
        for member in members:
            archive.writestr(member, _FB2)

    result = IngestService(read_fb2=unreachable, extract_fb2=unreachable).extract_poems_from_file(path)

    assert result.status == Status.ERROR
    assert result.errors[0].code == "fb2_zip_member_count"


@pytest.mark.parametrize("suffix", [".docx", ".fb2", ".fb2.zip"])
def test_container_or_xml_size_limit_is_checked_before_dispatch(tmp_path, suffix):
    path = tmp_path / f"book{suffix}"
    larger_fb2 = _FB2.replace(b"<section/>", b"<section><p>" + b"x" * 2048 + b"</p></section>")
    if suffix == ".docx":
        write_docx(path, _DOCX_BODY.replace("<w:p/>", f'<w:p><w:r><w:t>{"x" * 2048}</w:t></w:r></w:p>'))
    elif suffix == ".fb2.zip":
        with ZipFile(path, "w", ZIP_DEFLATED) as archive:
            archive.writestr("book.fb2", larger_fb2)
    else:
        path.write_bytes(larger_fb2)
    service = IngestService(
        limits=ArchiveLimits(4096, 1024), read_docx=unreachable, read_fb2=unreachable, extract_fb2=unreachable
    )
    result = service.extract_poems_from_file(path)

    assert result.status == Status.ERROR
    assert result.errors[0].code == "unpacked_limit_exceeded"
    assert "1024 байт" in result.errors[0].text


def test_plain_fb2_requires_fictionbook_root(tmp_path):
    path = tmp_path / "wrong.fb2"
    path.write_text("<html><body/></html>", encoding="utf-8")

    result = IngestService(read_fb2=unreachable, extract_fb2=unreachable).extract_poems_from_file(path)

    assert result.status == Status.ERROR
    assert result.errors[0].code == "invalid_fb2"


def test_error_during_fb2_iteration_is_not_an_empty_success(tmp_path):
    path = tmp_path / "broken.fb2"
    path.write_bytes(_FB2)

    def reader(_path, _limits):
        yield Fb2Section("body/1", 1, [])
        raise ReadError("bad_fb2_xml", "Загрузите исправную книгу.")

    def extractor(sections, _detector):
        list(sections)
        return ExtractionResult(Status.OK)

    events = []
    result = IngestService(read_fb2=reader, extract_fb2=extractor, record_event=events.append).extract_poems_from_file(path)

    assert result.status == Status.ERROR
    assert result.errors == [Message("bad_fb2_xml", "Загрузите исправную книгу.")]
    assert events[-1].errors == tuple(result.errors)


def test_fb2_reader_is_closed_when_extractor_finishes_early(tmp_path):
    path = tmp_path / "book.fb2"
    path.write_bytes(_FB2)
    closed = []

    def reader(_path, _limits):
        try:
            yield Fb2Section("body/1", 1, [])
            pytest.fail("Обработчик завершил чтение")
        finally:
            closed.append(True)

    def extractor(sections, _detector):
        next(iter(sections))
        return ExtractionResult(Status.ERROR, errors=[Message("partial_failed", "Повторите загрузку.")])

    result = IngestService(read_fb2=reader, extract_fb2=extractor).extract_poems_from_file(path)

    assert result.status == Status.ERROR
    assert closed == [True]


@pytest.mark.parametrize(
    ("filename", "expected_code"),
    [("book.doc", "legacy_doc"), ("book.pdf", "unsupported_format"), ("book.docx", "invalid_docx")],
)
def test_unsupported_and_corrupted_inputs_get_specific_diagnostics(tmp_path, filename, expected_code):
    path = tmp_path / filename
    path.write_bytes(b"invalid content")

    result = IngestService(read_docx=unreachable).extract_poems_from_file(path)

    assert result.status == Status.ERROR
    assert result.errors[0].code == expected_code


def test_missing_file_and_directory_are_rejected(tmp_path):
    path = tmp_path / "missing.txt"
    assert extract_poems_from_file(path).errors[0].code == "file_not_found"
    path.mkdir()
    assert extract_poems_from_file(path).errors[0].code == "unreadable_file"


def test_valid_formats_with_unconfigured_readers_return_explicit_errors(tmp_path):
    docx = tmp_path / "poem.docx"
    write_docx(docx)
    fb2 = tmp_path / "poem.fb2"
    fb2.write_bytes(_FB2)

    results = (
        IngestService(read_docx=None).extract_poems_from_file(docx),
        IngestService(read_fb2=None).extract_poems_from_file(fb2),
    )
    for result in results:
        assert result.status == Status.ERROR
        assert result.errors[0].code == "handler_unavailable"
