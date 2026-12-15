# Проверки карточки K1

Установите проект по [инструкции в README](../README.md). Запустите проверки из корня репозитория.

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_txt.py tests/integration
```

## Файлы TXT

Примеры находятся в [`samples/txt/`](../samples/txt/).

| Сценарий карточки | Файл | Ожидаемый результат |
| --- | --- | --- |
| Опорная фикстура плана | `poem.txt` | Одно стихотворение «Вечер у реки». Заголовок берется из первой строки, строфа занимает строки `3–6`. |
| TC-1 | `three_poems.txt` | Три стихотворения среди прозы. Границы в исходном файле — `5–8`, `14–17` и `23–31`. |
| TC-1а | `prose.txt` | Статус `ok`, список стихотворений пуст. В учете фиксируется успешное извлечение с числом `0`. |
| TC-K1-1 | `utf8_bom.txt` | BOM пропускается. Текст и границы совпадают с `poem.txt`. |
| TC-K1-2 | `crlf.txt` | Переводы строк преобразуются в LF с сохранением исходных номеров. |
| TC-K1-3 | `indent.txt` | Детектор получает табы, смешанные отступы, пустую строку и строку из пробельных символов. |
| TC-3а | `empty.txt` | Диагностика `empty_file` с предложением загрузить файл с текстом. |
| TC-3б | `binary.txt` | Диагностика `binary_file` с подсказкой о допустимых форматах. |
| TC-3д | `too_large.txt` | Диагностика `upload_limit_exceeded` при тестовом лимите 64 байта. |

Проверки также охватывают прозу с отступами, Windows-1251 и UTF-16, несовпадение содержимого с расширением и смешанные переводы строк.

## Запуск вручную

```powershell
.\.venv\Scripts\python.exe -m ingest samples/txt/three_poems.txt
.\.venv\Scripts\python.exe -m ingest samples/txt/prose.txt
.\.venv\Scripts\python.exe -m ingest samples/txt/binary.txt
```

При успешной проверке прозы команда выводит `poems: []` и сообщает «Стихотворений не найдено». Для бинарного файла команда выводит код `binary_file` в JSON и завершается с кодом `1`.

Минимальная проверка лимита и учета из Python.

```python
from ingest import IngestService
from ingest.models import ArchiveLimits, Status

events = []
service = IngestService(
    limits=ArchiveLimits(max_upload_bytes=64),
    record_event=events.append,
)
result = service.extract_poems_from_file("samples/txt/too_large.txt")

assert result.errors[0].code == "upload_limit_exceeded"
assert events[0].request_id == events[1].request_id
assert events[1].status == Status.ERROR
```

## Стыки

Интеграционные тесты проверяют порядок вызовов цепочек DOCX и FB2, выбор основной XML-части DOCX по связям пакета, передачу лимитов и предупреждений и ошибку при прерванном чтении FB2. В текстовых режимах проверяется маршрутизация, подтверждение написания и учет исхода. Читатели, детектор и словарь передаются в сервис как подставные зависимости.
