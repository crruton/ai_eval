# AI Eval: документация

Документация подключается к GitBook через Git Sync (конфиг `.gitbook.yaml`, оглавление `SUMMARY.md`).
Источник правды — файлы в этой папке; редактировать в GitBook напрямую не нужно.

| Раздел | Файл | Что внутри |
|---|---|---|
| Архитектура | [architecture-go.md](architecture-go.md) | как устроен сервис сейчас: службы, данные, вход, конфигурация, ограничения |
| Продукт | [service-design.md](service-design.md) | цели, метрики, приёмка, риски |
| Безопасность | [security/secrets.md](security/secrets.md) | Vault, переменные окружения, ротация |
| Процесс | [process/git-regulation.md](process/git-regulation.md) | ветки, MR, CI, защита веток |
| Решения | [decisions/README.md](decisions/README.md) | ADR: git-поток, Vault, язык, защита веток, видимость репо |
| Анализ | [analysis/README.md](analysis/README.md) | ценность фич, техдолг, дрейф и план |

## Правило актуализации

Документация обновляется в том же PR, что и код, если меняются архитектура, API, конфигурация, структура
или регламент. Подробности — в [регламенте](process/git-regulation.md), раздел 6.

## Связанные README

- [README корня](../README.md) — запуск и обзор
- [backend/](../backend/README.md) — сервисы Go
- [frontend/](../frontend/README.md) — веб-интерфейс
- [ai/](../ai/README.md) — наборы данных и исходный ноутбук
