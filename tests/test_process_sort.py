import pytest
from textual.widgets import DataTable

from src.app import SysAdminApp
from src.modules.performance import Module


@pytest.mark.asyncio
async def test_process_headers_toggle_sort_and_keep_it_after_refresh(monkeypatch):
    processes = [
        dict(pid=2, user="bob", state="S", cpu_percent=12.0, ram_percent=3.0,
             ram_bytes=1024, command="zeta"),
        dict(pid=10, user="alice", state="R", cpu_percent=2.0, ram_percent=12.0,
             ram_bytes=1024**2, command="alpha"),
    ]
    monkeypatch.setattr(Module, "_process_rows", lambda self: [row.copy() for row in processes])
    monkeypatch.setattr(Module, "_process_io", lambda self, pid: {
        "read_bytes": 1024**2 if pid == 2 else 1024,
        "write_bytes": 0,
    })
    monkeypatch.setattr(Module, "_network_connections_by_pid", lambda self: {2: 2, 10: 12})

    app = SysAdminApp()
    async with app.run_test(size=(120, 32)) as pilot:
        app.performance_refresh_timer.pause()
        table = app.query_one("#process_table", DataTable)

        def visible_pids():
            return [table.get_row_at(index)[0] for index in range(table.row_count)]

        # Click each rendered header, including the columns with formatted byte counts.
        ascending_first = ["2", "10", "10", "10", "2", "2", "10", "2", "10"]
        x = table.styles.gutter.left
        for column, expected in zip(table.ordered_columns, ascending_first):
            cursor_pid = table.get_row_at(table.cursor_row)[0]
            offset = (x + 1, table.styles.gutter.top)
            await pilot.click(table, offset=offset)
            ascending = visible_pids()
            assert ascending[0] == expected, column.key.value
            assert table.get_row_at(table.cursor_row)[0] == cursor_pid

            await pilot.click(table, offset=offset)
            assert visible_pids() == ascending[::-1], column.key.value
            await app._refresh_process_table()
            assert visible_pids() == ascending[::-1], column.key.value
            x += column.get_render_width(table)

        await pilot.resize_terminal(44, 32)
        table.scroll_to(x=table.max_scroll_x, animate=False)
        await pilot.pause()
        scroll_x = table.scroll_x
        assert scroll_x > 0
        command_header = (table.content_region.width - 2, table.styles.gutter.top)
        await pilot.click(table, offset=command_header)
        assert visible_pids() == ["10", "2"]
        assert table.scroll_x == scroll_x
        await pilot.click(table, offset=command_header)
        assert visible_pids() == ["2", "10"]
