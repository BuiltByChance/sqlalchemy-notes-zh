"""从项目根目录运行 python -m examples，依次验证全部章节。"""

from . import (
    async_io,
    bulk_writes,
    core_basics,
    core_queries,
    migrations_demo,
    orm_session,
    relationships,
    transactions,
)


def main() -> None:
    if not __debug__:
        raise SystemExit("请使用 python -m examples 运行，以启用示例断言。")
    chapters = (
        core_basics, core_queries, orm_session, relationships,
        transactions, async_io, migrations_demo, bulk_writes,
    )
    for index, chapter in enumerate(chapters, start=1):
        print(f"\n[{index:02d}] {chapter.__name__}", flush=True)
        chapter.main()
    print(f"\n{len(chapters)}/{len(chapters)} chapters passed")


if __name__ == "__main__":
    main()
