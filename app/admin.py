"""Администрирование из командной строки: `python -m app.admin <команда>`.

    stats                     сколько пользователей, проектов, прогонов
    users                     список зарегистрированных пользователей
    set-password EMAIL        задать пароль (когда почта для сброса не настроена)
    verify EMAIL              отметить почту подтверждённой
    delete-user EMAIL         удалить аккаунт со всеми данными
    backup PATH               согласованная копия базы без остановки сервиса
    sweep                     убрать истёкшие сессии и брошенные гостевые аккаунты
    compact                   сжать наборы кейсов в старых прогонах и вернуть место на диске (VACUUM)
    copy-to-postgres PATH     перенести все данные из файла SQLite в PostgreSQL из DATABASE_URL (целевая база пустая)
    grant-plan ВЛАДЕЛЕЦ ТАРИФ ДНЕЙ   выдать тариф вручную (договор, возврат, подарок); ВЛАДЕЛЕЦ — почта
                              или team:<id команды>; ТАРИФ — pro, team, enterprise или free (снять тариф)
    plans                     действующие тарифы и последние платежи
    check-config              проверить настройки для ENV=production
"""
from __future__ import annotations

import getpass
import os
import sys
import time

from .config import Settings
from .db import connect, dumps_z, loads
from .jobs import Janitor
from .security import hash_password


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    cfg = Settings()
    cmd = args[0] if args else ""
    if cmd == "check-config":
        problems = Settings.production_problems(type("C", (), {**cfg.__dict__, "env": "production"})())
        for p in problems:
            print("  -", p)
        print("OK: настройки годятся для production" if not problems else f"Проблем: {len(problems)}")
        return 1 if problems else 0
    if cmd == "copy-to-postgres":
        if len(args) < 2 or not cfg.database_url:
            print("Укажите путь к файлу SQLite и задайте DATABASE_URL целевой базы PostgreSQL")
            return 2
        from .db import DB, PostgresDB, copy_sqlite_to_postgres
        target = PostgresDB(cfg.database_url, 2)
        try:
            copied = copy_sqlite_to_postgres(DB(args[1]), target)
        except ValueError as ex:
            print(ex)
            return 1
        finally:
            target.close()
        for table, n in copied.items():
            print(f"{n:>10}  {table}")
        print("Готово. Запустите сервис с тем же SECRET_KEY, что был у установки на SQLite.")
        return 0
    if cmd in ("grant-plan", "plans"):
        return billing_command(cmd, args, connect(cfg))
    if cmd not in ("stats", "users", "set-password", "verify", "delete-user", "backup", "sweep", "compact"):
        print(__doc__)
        return 2
    db = connect(cfg)
    need_arg = cmd in ("set-password", "verify", "delete-user", "backup")
    if need_arg and len(args) < 2:
        print(__doc__)
        return 2
    if cmd == "stats":
        for label, sql in [("зарегистрированных пользователей", "SELECT COUNT(*) c FROM users WHERE is_guest=0"),
                           ("гостей", "SELECT COUNT(*) c FROM users WHERE is_guest=1"),
                           ("проектов", "SELECT COUNT(*) c FROM projects"), ("прогонов", "SELECT COUNT(*) c FROM runs"),
                           ("прогонов за сутки", f"SELECT COUNT(*) c FROM runs WHERE created_at>{time.time() - 86400}"),
                           ("извлечений графа", "SELECT COUNT(*) c FROM extractions"),
                           ("своих пакетов", "SELECT COUNT(*) c FROM custom_packs")]:
            print(f"{db.one(sql)['c']:>8}  {label}")
    elif cmd == "users":
        for u in db.q("SELECT * FROM users WHERE is_guest=0 ORDER BY created_at"):
            seen = time.strftime("%Y-%m-%d", time.localtime(u["last_seen_at"])) if u["last_seen_at"] else "—"
            print(f"{u['email']:<40} создан {time.strftime('%Y-%m-%d', time.localtime(u['created_at']))}  был {seen}"
                  f"  {'почта подтверждена' if u['email_verified'] else 'почта не подтверждена'}")
    elif cmd == "backup":
        if db.kind == "postgres":
            print("База — PostgreSQL: снимайте копию штатно, например: pg_dump \"$DATABASE_URL\" > backup.sql")
            return 1
        db.backup(args[1])
        print("Копия сохранена:", args[1])
    elif cmd == "sweep":
        print(Janitor(db, cfg.guest_ttl_days, cfg.run_timeout, cfg.run_retention_days).sweep())
    elif cmd == "compact" and db.kind == "postgres":
        print("База — PostgreSQL: наборы кейсов всегда хранятся сжатыми, место освобождает autovacuum.")
    elif cmd == "compact":
        before = os.path.getsize(cfg.db_path)
        rows = db.q("SELECT id, suite FROM runs WHERE typeof(suite)='text'")
        for r in rows:
            db.x("UPDATE runs SET suite=? WHERE id=?", dumps_z(loads(r["suite"])), r["id"])
        db.x("VACUUM")
        print(f"Сжато прогонов: {len(rows)}; размер базы: {before / 1048576:.1f} → {os.path.getsize(cfg.db_path) / 1048576:.1f} МБ")
    else:
        user = db.one("SELECT * FROM users WHERE email=?", args[1].strip().lower())
        if not user:
            print("Пользователь не найден:", args[1])
            return 1
        if cmd == "set-password":
            password = args[2] if len(args) > 2 else getpass.getpass("Новый пароль: ")
            if len(password) < 8:
                print("Пароль должен быть не короче 8 символов")
                return 1
            db.x("UPDATE users SET password_hash=? WHERE id=?", hash_password(password), user["id"])
            db.x("DELETE FROM sessions WHERE user_id=?", user["id"])
            print("Пароль обновлён, активные сессии закрыты")
        elif cmd == "verify":
            db.x("UPDATE users SET email_verified=1 WHERE id=?", user["id"])
            print("Почта отмечена подтверждённой")
        else:
            db.x("DELETE FROM users WHERE id=?", user["id"])
            db.x("DELETE FROM runs WHERE user_id=?", user["id"])
            print("Аккаунт удалён")
    return 0


def billing_command(cmd: str, args: list[str], db) -> int:
    from .billing import DAY, PLANS
    if cmd == "plans":
        for s in db.q("SELECT * FROM subscriptions WHERE paid_until>? ORDER BY paid_until", time.time()):
            owner = s["owner_id"]
            if s["owner_kind"] == "user":
                u = db.one("SELECT email FROM users WHERE id=?", owner)
                owner = u["email"] if u else owner
            else:
                t = db.one("SELECT name FROM teams WHERE id=?", owner)
                owner = f"команда «{t['name']}» (team:{owner})" if t else f"team:{owner}"
            print(f"{s['plan']:<11} до {time.strftime('%Y-%m-%d', time.localtime(s['paid_until']))}  {owner}")
        for p in db.q("SELECT * FROM payments ORDER BY created_at DESC LIMIT 20"):
            print(f"  платёж {time.strftime('%Y-%m-%d %H:%M', time.localtime(p['created_at']))}  {p['status']:<9} "
                  f"{p['amount'] // 100:>7} ₽  {p['plan']}/{p['period']}  {p['user_email']}")
        return 0
    if len(args) < 4 or args[2] not in PLANS:
        print("grant-plan ВЛАДЕЛЕЦ ТАРИФ ДНЕЙ, где ТАРИФ: " + ", ".join(PLANS))
        return 2
    who, plan, days = args[1], args[2], int(args[3])
    if who.startswith("team:"):
        kind, owner = "team", who[5:]
        if not db.one("SELECT 1 FROM teams WHERE id=?", owner):
            print("Команда не найдена:", owner)
            return 1
    else:
        kind = "user"
        u = db.one("SELECT id FROM users WHERE email=?", who.strip().lower())
        if not u:
            print("Пользователь не найден:", who)
            return 1
        owner = u["id"]
    if (PLANS[plan].kind == "team") != (kind == "team") and plan != "free":
        print("Тарифы team и enterprise выдаются команде (team:<id>), pro — пользователю")
        return 2
    until = time.time() + days * DAY if plan != "free" else time.time()
    db.x("INSERT INTO subscriptions (owner_kind, owner_id, plan, paid_until, updated_at) VALUES (?,?,?,?,?) "
         "ON CONFLICT (owner_kind, owner_id) DO UPDATE SET plan=excluded.plan, paid_until=excluded.paid_until, "
         "updated_at=excluded.updated_at", kind, owner, plan, until, time.time())
    print("Тариф снят" if plan == "free" else f"Тариф {plan} действует до {time.strftime('%Y-%m-%d', time.localtime(until))}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
