from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QPlainTextEdit,
    QSplitter,
    QStatusBar,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)


_API_PRELUDE = """
lib_dir=$1
shift
source "$lib_dir/utils"
source "$lib_dir/database"
source "$lib_dir/table"
source "$lib_dir/rows"
"""


class DatabaseApi:
    """Run the existing Bash storage API without reimplementing its rules."""

    def __init__(self, root: Path) -> None:
        self.root = root.expanduser().resolve()
        self.lib_dir = Path(__file__).resolve().parent / "lib"

    def set_root(self, root: Path) -> None:
        self.root = root.expanduser().resolve()

    def _run(self, script: str, *args: str) -> bytes:
        try:
            result = subprocess.run(
                [
                    "bash",
                    "-c",
                    _API_PRELUDE + script,
                    "db-shell-gui",
                    str(self.lib_dir),
                    *(str(arg) for arg in args),
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                check=False,
            )
        except OSError as exc:
            raise RuntimeError(f"Could not run the db-shell API: {exc}") from exc

        if result.returncode != 0:
            error = (result.stderr or result.stdout).decode("utf-8", errors="replace").strip()
            raise RuntimeError(error or "The db-shell API operation failed.")
        return result.stdout

    @staticmethod
    def _lines(output: bytes) -> list[str]:
        return output.decode("utf-8", errors="replace").splitlines()

    def list_databases(self) -> list[str]:
        return self._lines(self._run('list_databases "$1"', str(self.root)))

    def create_database(self, name: str) -> None:
        self._run(
            'validate_type "String" "$1" || { echo "Invalid database name." >&2; exit 1; }; '
            '[[ ! -e "$2" ]] || { echo "Database already exists." >&2; exit 1; }; '
            'create_database "$2"',
            name,
            str(self.root / name),
        )

    def drop_database(self, name: str) -> None:
        self._run(
            'validate_type "String" "$1" || { echo "Invalid database name." >&2; exit 1; }; '
            'drop_database "$2"',
            name,
            str(self.root / name),
        )

    def list_tables(self, database: str) -> list[str]:
        return self._lines(self._run('list_tables "$1"', str(self.root / database)))

    def supported_types(self) -> list[str]:
        output = self._run('printf "%s\\0" "${g_supported_data_types[@]}"')
        return [value.decode("utf-8") for value in output.split(b"\0") if value]

    def table_metadata(self, database: str, table: str) -> tuple[list[str], list[str]]:
        output = self._run(
            '_row_load_metadata "$1/.$2.meta" columns types || exit 1; '
            'printf "%s\\0" "${#columns[@]}" "${columns[@]}" "${types[@]}"',
            str(self.root / database),
            table,
        )
        parts = output.rstrip(b"\0").split(b"\0")
        try:
            count = int(parts[0])
        except (IndexError, ValueError) as exc:
            raise RuntimeError("The db-shell API returned invalid table metadata.") from exc
        if count < 1 or len(parts) != count * 2 + 1:
            raise RuntimeError("The db-shell API returned incomplete table metadata.")
        columns = [value.decode("utf-8", errors="replace") for value in parts[1 : count + 1]]
        types = [value.decode("utf-8", errors="replace") for value in parts[count + 1 :]]
        return columns, types

    def create_table(
        self, database: str, table: str, columns: list[str], types: list[str]
    ) -> None:
        self._run(
            'table_dir=$1; table_name=$2; shift 2; columns=(); types=(); '
            'while (($#)); do columns+=("$1"); types+=("$2"); shift 2; done; '
            'create_table "$table_dir" "$table_name" columns types',
            str(self.root / database),
            table,
            *(value for pair in zip(columns, types) for value in pair),
        )

    def drop_table(self, database: str, table: str) -> None:
        self._run('drop_table "$1" "$2"', str(self.root / database), table)

    def select(
        self,
        database: str,
        table: str,
        column_index: int | None = None,
        value: str = "",
    ) -> str:
        if column_index is None:
            script = (
                'table_dir=$1; table_name=$2; fields=(); values=(); '
                'select_from_table "$table_dir" "$table_name" all fields values'
            )
            args = (str(self.root / database), table)
        else:
            script = (
                'table_dir=$1; table_name=$2; field=$3; filter_value=$4; '
                'fields=("$field"); values=("$filter_value"); '
                'select_from_table "$table_dir" "$table_name" filtered fields values'
            )
            args = (str(self.root / database), table, str(column_index), value)
        return self._run(script, *args).decode("utf-8", errors="replace")

    def insert_row(self, database: str, table: str, values: list[str]) -> None:
        self._run(
            'table_dir=$1; table_name=$2; shift 2; values=("$@"); '
            'insert_row "$table_dir" "$table_name" values',
            str(self.root / database),
            table,
            *values,
        )

    def update_row(
        self, database: str, table: str, primary_key: str, column: str, value: str
    ) -> None:
        self._run(
            'update_row "$1" "$2" "$3" "$4" "$5"',
            str(self.root / database),
            table,
            primary_key,
            column,
            value,
        )

    def delete_row(self, database: str, table: str, primary_key: str) -> None:
        self._run(
            'delete_row "$1" "$2" "$3"',
            str(self.root / database),
            table,
            primary_key,
        )


class CreateTableDialog(QDialog):
    def __init__(self, data_types: list[str], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Create table")
        self.setMinimumWidth(420)
        self.data_types = data_types
        self.column_rows: list[tuple[QLineEdit, QComboBox]] = []

        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.table_name = QLineEdit()
        self.table_name.setPlaceholderText("e.g. customers")
        form.addRow("Table name", self.table_name)
        layout.addLayout(form)

        layout.addWidget(QLabel("Columns"))
        self.columns_layout = QVBoxLayout()
        layout.addLayout(self.columns_layout)
        self.add_column(primary=True)
        self.add_column()

        add_button = QPushButton("Add column")
        add_button.clicked.connect(self.add_column)
        layout.addWidget(add_button, alignment=Qt.AlignmentFlag.AlignLeft)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Cancel | QDialogButtonBox.StandardButton.Ok
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def add_column(self, checked: bool = False, primary: bool = False) -> None:
        del checked
        row = QWidget()
        row_layout = QHBoxLayout(row)
        row_layout.setContentsMargins(0, 0, 0, 0)
        name = QLineEdit()
        name.setPlaceholderText("Column name")
        data_type = QComboBox()
        data_type.addItems(self.data_types)
        row_layout.addWidget(name, 1)
        row_layout.addWidget(data_type)
        if primary:
            row_layout.addWidget(QLabel("Primary key"))
        else:
            remove = QPushButton("Remove")
            remove.clicked.connect(lambda: self.remove_column(row))
            row_layout.addWidget(remove)
        self.columns_layout.addWidget(row)
        self.column_rows.append((name, data_type))

    def remove_column(self, row: QWidget) -> None:
        index = self.columns_layout.indexOf(row)
        if index < 0:
            return
        self.columns_layout.takeAt(index)
        self.column_rows.pop(index)
        row.deleteLater()

    def definitions(self) -> tuple[list[str], list[str]]:
        names = [name.text().strip() for name, _ in self.column_rows]
        types = [data_type.currentText() for _, data_type in self.column_rows]
        return names, types


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.api = DatabaseApi(Path(__file__).resolve().parent / "dbs")
        self.database: str | None = None
        self.table: str | None = None
        self.setWindowTitle("db-shell Studio")
        self.resize(1100, 720)
        self.setMinimumSize(820, 560)
        self.setStyleSheet(
            """
            QWidget { background: #f5f7fb; color: #20283a; font-size: 13px; }
            QMainWindow { background: #f5f7fb; }
            QLabel#title { font-size: 24px; font-weight: 700; }
            QLabel#subtitle { color: #68738a; }
            QPushButton {
                background: #ffffff; border: 1px solid #d8deea; border-radius: 7px;
                padding: 8px 13px; font-weight: 600;
            }
            QPushButton:hover { background: #eef2ff; border-color: #8798e8; }
            QPushButton#primary {
                background: #4f62d8; border-color: #4f62d8; color: white;
            }
            QPushButton#primary:hover { background: #4052c5; }
            QLineEdit, QComboBox, QSpinBox, QListWidget, QPlainTextEdit, QTableWidget {
                background: white; border: 1px solid #d8deea; border-radius: 7px;
                padding: 7px; selection-background-color: #dfe5ff;
            }
            QListWidget::item { padding: 8px; border-radius: 5px; }
            QListWidget::item:selected { background: #e6eaff; color: #3548b8; }
            QHeaderView::section {
                background: #edf0f7; border: 0; padding: 8px; font-weight: 600;
            }
            QStatusBar { background: white; color: #68738a; }
            """
        )
        self._status_bar = QStatusBar(self)
        self.setStatusBar(self._status_bar)
        self.pages = QStackedWidget()
        self.setCentralWidget(self.pages)
        self._build_databases_page()
        self._build_workspace_page()
        self._status_bar.showMessage("Ready")
        self.refresh_databases()

    def _heading(self, title: str, subtitle: str) -> QVBoxLayout:
        layout = QVBoxLayout()
        title_label = QLabel(title)
        title_label.setObjectName("title")
        subtitle_label = QLabel(subtitle)
        subtitle_label.setObjectName("subtitle")
        layout.addWidget(title_label)
        layout.addWidget(subtitle_label)
        return layout

    def _build_databases_page(self) -> None:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(30, 26, 30, 24)
        layout.setSpacing(16)
        layout.addLayout(self._heading("db-shell Studio", "Manage your local databases"))

        path_row = QHBoxLayout()
        path_row.addWidget(QLabel("Database folder"))
        self.root_input = QLineEdit(str(self.api.root))
        path_row.addWidget(self.root_input, 1)
        browse_button = QPushButton("Browse")
        browse_button.clicked.connect(self.choose_root)
        path_row.addWidget(browse_button)
        refresh_button = QPushButton("Refresh")
        refresh_button.clicked.connect(self.refresh_databases)
        path_row.addWidget(refresh_button)
        layout.addLayout(path_row)

        self.database_list = QListWidget()
        self.database_list.itemDoubleClicked.connect(self.connect_database)
        layout.addWidget(self.database_list, 1)

        actions = QHBoxLayout()
        create_button = QPushButton("Create database")
        create_button.setObjectName("primary")
        create_button.clicked.connect(self.create_database)
        connect_button = QPushButton("Connect")
        connect_button.setObjectName("primary")
        connect_button.clicked.connect(self.connect_database)
        drop_button = QPushButton("Drop database")
        drop_button.clicked.connect(self.drop_database)
        actions.addWidget(create_button)
        actions.addStretch(1)
        actions.addWidget(drop_button)
        actions.addWidget(connect_button)
        layout.addLayout(actions)
        self.pages.addWidget(page)

    def _build_workspace_page(self) -> None:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(30, 26, 30, 24)
        layout.setSpacing(16)

        header = QHBoxLayout()
        back_button = QPushButton("Databases")
        back_button.clicked.connect(self.show_databases)
        header.addWidget(back_button)
        self.workspace_title = QLabel()
        self.workspace_title.setObjectName("title")
        header.addWidget(self.workspace_title, 1)
        refresh_button = QPushButton("Refresh tables")
        refresh_button.clicked.connect(self.refresh_tables)
        header.addWidget(refresh_button)
        layout.addLayout(header)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        table_panel = QWidget()
        table_layout = QVBoxLayout(table_panel)
        table_layout.setContentsMargins(0, 0, 0, 0)
        table_layout.addWidget(QLabel("Tables"))
        self.table_list = QListWidget()
        self.table_list.currentTextChanged.connect(self.select_table)
        table_layout.addWidget(self.table_list, 1)
        create_table_button = QPushButton("Create table")
        create_table_button.setObjectName("primary")
        create_table_button.clicked.connect(self.create_table)
        table_layout.addWidget(create_table_button)
        splitter.addWidget(table_panel)

        data_panel = QWidget()
        data_layout = QVBoxLayout(data_panel)
        data_layout.setContentsMargins(0, 0, 0, 0)
        self.preview_title = QLabel("Select a table to view its rows")
        self.preview_title.setStyleSheet("font-size: 16px; font-weight: 700;")
        data_layout.addWidget(self.preview_title)

        filter_row = QHBoxLayout()
        self.filter_column = QComboBox()
        self.filter_column.setMinimumWidth(140)
        self.filter_value = QLineEdit()
        self.filter_value.setPlaceholderText("Exact value")
        filter_button = QPushButton("Filter")
        filter_button.clicked.connect(self.filter_rows)
        all_rows_button = QPushButton("All rows")
        all_rows_button.clicked.connect(self.show_all_rows)
        filter_row.addWidget(self.filter_column)
        filter_row.addWidget(self.filter_value, 1)
        filter_row.addWidget(filter_button)
        filter_row.addWidget(all_rows_button)
        data_layout.addLayout(filter_row)

        self.preview = QPlainTextEdit()
        self.preview.setReadOnly(True)
        self.preview.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.preview.setStyleSheet("font-family: 'DejaVu Sans Mono', monospace;")
        data_layout.addWidget(self.preview, 1)

        actions = QHBoxLayout()
        for label, callback in (
            ("Insert row", self.insert_row),
            ("Update row", self.update_row),
            ("Delete row", self.delete_row),
            ("Drop table", self.drop_table),
        ):
            button = QPushButton(label)
            button.clicked.connect(callback)
            actions.addWidget(button)
        actions.addStretch(1)
        data_layout.addLayout(actions)
        splitter.addWidget(data_panel)
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 3)
        layout.addWidget(splitter, 1)
        self.pages.addWidget(page)

    def _sync_root(self) -> None:
        value = self.root_input.text().strip()
        if not value:
            raise RuntimeError("Choose a database folder.")
        self.api.set_root(Path(value))

    def _show_error(self, title: str, error: Exception) -> None:
        QMessageBox.critical(self, title, str(error))

    def _selected_database(self) -> str | None:
        item = self.database_list.currentItem()
        if item is None:
            QMessageBox.information(self, "Select a database", "Choose a database first.")
            return None
        return item.text()

    def _selected_table(self) -> str | None:
        if self.database is None or self.table is None:
            QMessageBox.information(self, "Select a table", "Choose a table first.")
            return None
        return self.table

    def choose_root(self) -> None:
        selected = QFileDialog.getExistingDirectory(
            self, "Choose the folder containing databases", self.root_input.text()
        )
        if selected:
            self.root_input.setText(selected)
            self.refresh_databases()

    def refresh_databases(self) -> None:
        try:
            self._sync_root()
            databases = self.api.list_databases()
        except (RuntimeError, OSError) as exc:
            self._show_error("Could not list databases", exc)
            return
        self.database_list.clear()
        self.database_list.addItems(databases)
        self._status_bar.showMessage(f"{len(databases)} database(s)")

    def create_database(self) -> None:
        name, accepted = QInputDialog.getText(self, "Create database", "Database name:")
        if not accepted:
            return
        try:
            self._sync_root()
            self.api.create_database(name.strip())
        except (RuntimeError, OSError) as exc:
            self._show_error("Could not create database", exc)
            return
        self.refresh_databases()

    def drop_database(self) -> None:
        name = self._selected_database()
        if name is None:
            return
        answer = QMessageBox.question(
            self,
            "Drop database",
            f"Drop “{name}” and all its tables?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            self._sync_root()
            self.api.drop_database(name)
        except (RuntimeError, OSError) as exc:
            self._show_error("Could not drop database", exc)
            return
        self.refresh_databases()

    def connect_database(self) -> None:
        name = self._selected_database()
        if name is None:
            return
        self.database = name
        self.workspace_title.setText(name)
        self.pages.setCurrentIndex(1)
        self.refresh_tables()

    def show_databases(self) -> None:
        self.database = None
        self.table = None
        self.pages.setCurrentIndex(0)
        self.refresh_databases()

    def refresh_tables(self) -> None:
        if self.database is None:
            return
        try:
            tables = self.api.list_tables(self.database)
        except (RuntimeError, OSError) as exc:
            self._show_error("Could not list tables", exc)
            return
        self.table = None
        self.table_list.blockSignals(True)
        self.table_list.clear()
        self.table_list.addItems(tables)
        self.table_list.blockSignals(False)
        self.preview_title.setText("Select a table to view its rows")
        self.preview.clear()
        self.filter_column.clear()
        self._status_bar.showMessage(f"{len(tables)} table(s) in {self.database}")

    def select_table(self, table: str) -> None:
        if not table or self.database is None:
            self.table = None
            return
        self.table = table
        self.preview_title.setText(table)
        try:
            columns, _ = self.api.table_metadata(self.database, table)
            self.filter_column.clear()
            self.filter_column.addItems(columns)
            self.show_all_rows()
        except (RuntimeError, OSError) as exc:
            self._show_error("Could not read table", exc)

    def show_all_rows(self) -> None:
        table = self._selected_table()
        if table is None:
            return
        try:
            self.preview.setPlainText(self.api.select(self.database or "", table))
        except (RuntimeError, OSError) as exc:
            self._show_error("Could not read rows", exc)

    def filter_rows(self) -> None:
        table = self._selected_table()
        if table is None:
            return
        column_index = self.filter_column.currentIndex()
        if column_index < 0:
            return
        try:
            self.preview.setPlainText(
                self.api.select(
                    self.database or "", table, column_index + 1, self.filter_value.text()
                )
            )
        except (RuntimeError, OSError) as exc:
            self._show_error("Could not filter rows", exc)

    def create_table(self) -> None:
        if self.database is None:
            return
        try:
            data_types = self.api.supported_types()
        except (RuntimeError, OSError) as exc:
            self._show_error("Could not load data types", exc)
            return
        dialog = CreateTableDialog(data_types, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        columns, types = dialog.definitions()
        try:
            self.api.create_table(
                self.database, dialog.table_name.text().strip(), columns, types
            )
        except (RuntimeError, OSError) as exc:
            self._show_error("Could not create table", exc)
            return
        self.refresh_tables()

    def drop_table(self) -> None:
        table = self._selected_table()
        if table is None:
            return
        answer = QMessageBox.question(
            self,
            "Drop table",
            f"Drop “{table}” and all its rows?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            self.api.drop_table(self.database or "", table)
        except (RuntimeError, OSError) as exc:
            self._show_error("Could not drop table", exc)
            return
        self.refresh_tables()

    def insert_row(self) -> None:
        table = self._selected_table()
        if table is None:
            return
        try:
            columns, types = self.api.table_metadata(self.database or "", table)
        except (RuntimeError, OSError) as exc:
            self._show_error("Could not read table metadata", exc)
            return

        dialog = QDialog(self)
        dialog.setWindowTitle(f"Insert row into {table}")
        form = QFormLayout(dialog)
        fields: list[QLineEdit] = []
        for column, data_type in zip(columns, types):
            field = QLineEdit()
            field.setPlaceholderText(data_type)
            form.addRow(column, field)
            fields.append(field)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Cancel | QDialogButtonBox.StandardButton.Ok
        )
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            self.api.insert_row(
                self.database or "", table, [field.text() for field in fields]
            )
        except (RuntimeError, OSError) as exc:
            self._show_error("Could not insert row", exc)
            return
        self.show_all_rows()

    def update_row(self) -> None:
        table = self._selected_table()
        if table is None:
            return
        try:
            columns, types = self.api.table_metadata(self.database or "", table)
        except (RuntimeError, OSError) as exc:
            self._show_error("Could not read table metadata", exc)
            return
        if len(columns) < 2:
            QMessageBox.information(
                self, "Nothing to update", "This table has no non-primary-key columns."
            )
            return
        primary_key, accepted = QInputDialog.getText(
            self, "Update row", f"Value for primary key ({columns[0]}):"
        )
        if not accepted:
            return
        column, accepted = QInputDialog.getItem(
            self, "Update row", "Column to update:", columns[1:], 0, False
        )
        if not accepted:
            return
        value, accepted = QInputDialog.getText(
            self, "Update row", f"New value ({types[columns.index(column)]}):"
        )
        if not accepted:
            return
        try:
            self.api.update_row(self.database or "", table, primary_key, column, value)
        except (RuntimeError, OSError) as exc:
            self._show_error("Could not update row", exc)
            return
        self.show_all_rows()

    def delete_row(self) -> None:
        table = self._selected_table()
        if table is None:
            return
        try:
            columns, _ = self.api.table_metadata(self.database or "", table)
        except (RuntimeError, OSError) as exc:
            self._show_error("Could not read table metadata", exc)
            return
        primary_key, accepted = QInputDialog.getText(
            self, "Delete row", f"Value for primary key ({columns[0]}):"
        )
        if not accepted:
            return
        try:
            self.api.delete_row(self.database or "", table, primary_key)
        except (RuntimeError, OSError) as exc:
            self._show_error("Could not delete row", exc)
            return
        self.show_all_rows()


def main() -> int:
    app = QApplication(sys.argv)
    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
