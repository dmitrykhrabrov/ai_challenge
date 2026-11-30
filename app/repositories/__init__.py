"""Адаптеры портов из ``app.ports``.

Импортируйте конкретный модуль, а не пакет: PostgreSQL-адаптер тянет
``psycopg``, файловым адаптерам он не нужен.

    from app.repositories.transactions_pg import PostgresTransactionRepository
    from app.repositories.sessions_file import FileSessionRepository
    from app.repositories.profiles_file import FileProfileRepository
"""
