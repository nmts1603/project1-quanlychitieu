"""Xử lý nghiệp vụ (Model): ví, danh mục, giao dịch, ngân sách, thống kê.

Mọi hàm nhận `conn` (kết nối sqlite3) nên có thể kiểm thử mà không cần Flask.
Lỗi nhập liệu được báo bằng ValueError với thông báo tiếng Việt.
"""
import csv
import io
import re
import sqlite3
from datetime import date, datetime

INCOME = "income"
EXPENSE = "expense"
WARN_PERCENT = 80  # đạt mức này thì cảnh báo "gần hết hạn mức"
MONTH_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")


# ---------------------------------------------------------------- tiện ích
def parse_amount(value):
    """Đổi '50.000', '50,000đ', '50000' thành số nguyên dương."""
    if value is None or str(value).strip() == "":
        raise ValueError("Vui lòng nhập số tiền.")
    s = str(value).strip().lower()
    for token in ("vnđ", "vnd", "₫", "đ"):
        s = s.replace(token, "")
    s = re.sub(r"[\s.,]", "", s)
    if not s.isdigit():
        raise ValueError("Số tiền không hợp lệ, chỉ nhập chữ số (ví dụ 50000).")
    amount = int(s)
    if amount <= 0:
        raise ValueError("Số tiền phải lớn hơn 0.")
    if amount > 10**13:
        raise ValueError("Số tiền quá lớn.")
    return amount


def parse_balance(value):
    """Số dư ví: cho phép để trống (= 0) và số âm."""
    if value is None or str(value).strip() == "":
        return 0
    s = str(value).strip().lower()
    negative = s.startswith("-")
    s = s.lstrip("-")
    for token in ("vnđ", "vnd", "₫", "đ"):
        s = s.replace(token, "")
    s = re.sub(r"[\s.,]", "", s)
    if not s.isdigit():
        raise ValueError("Số dư không hợp lệ, chỉ nhập chữ số.")
    n = int(s)
    if n > 10**13:
        raise ValueError("Số dư quá lớn.")
    return -n if negative else n


def parse_date(value):
    try:
        return datetime.strptime((value or "").strip(), "%Y-%m-%d").date().isoformat()
    except ValueError:
        raise ValueError("Ngày không hợp lệ.") from None


def _to_int(value, message):
    try:
        return int(value)
    except (TypeError, ValueError):
        raise ValueError(message) from None


def today_str():
    return date.today().isoformat()


def current_month():
    return date.today().strftime("%Y-%m")


def parse_month(value):
    """Lấy 'YYYY-MM' từ tham số URL; sai định dạng thì dùng tháng hiện tại."""
    value = (value or "").strip()
    return value if MONTH_RE.match(value) else current_month()


def month_bounds(month_year):
    """Trả về (ngày đầu tháng, ngày đầu tháng sau) dạng ISO."""
    year, month = int(month_year[:4]), int(month_year[5:7])
    start = f"{year:04d}-{month:02d}-01"
    ny, nm = (year + 1, 1) if month == 12 else (year, month + 1)
    return start, f"{ny:04d}-{nm:02d}-01"


def shift_month(month_year, delta):
    year, month = int(month_year[:4]), int(month_year[5:7])
    index = year * 12 + (month - 1) + delta
    return f"{index // 12:04d}-{index % 12 + 1:02d}"


def month_label(month_year):
    return f"Tháng {int(month_year[5:7])}/{month_year[:4]}"


# --------------------------------------------------------------------- ví
_HELD = (
    "COALESCE((SELECT SUM(r.held_amount) FROM reserves r "
    "WHERE r.wallet_id = w.id AND r.status = 'active'), 0)"
)
_WALLET_SQL = (
    "SELECT w.*, (SELECT COUNT(*) FROM transactions t WHERE t.wallet_id = w.id) AS tx_count, "
    f"{_HELD} AS held, w.balance - {_HELD} AS available FROM wallets w"
)


def list_wallets(conn):
    """Mỗi ví có: balance (số dư), held (đang giữ), available (khả dụng = số dư - đang giữ)."""
    return conn.execute(_WALLET_SQL + " ORDER BY w.id").fetchall()


def get_wallet(conn, wallet_id):
    return conn.execute(_WALLET_SQL + " WHERE w.id = ?", (wallet_id,)).fetchone()


def total_balance(conn):
    return conn.execute("SELECT COALESCE(SUM(balance), 0) FROM wallets").fetchone()[0]


def total_held(conn):
    return conn.execute(
        "SELECT COALESCE(SUM(held_amount), 0) FROM reserves WHERE status = 'active'"
    ).fetchone()[0]


def _clean_name(name, label):
    name = (name or "").strip()
    if not name:
        raise ValueError(f"Vui lòng nhập tên {label}.")
    if len(name) > 40:
        raise ValueError(f"Tên {label} tối đa 40 ký tự.")
    return name


def add_wallet(conn, name, balance=0):
    name = _clean_name(name, "ví")
    balance = parse_balance(balance)
    try:
        with conn:
            cur = conn.execute(
                "INSERT INTO wallets (wallet_name, balance) VALUES (?, ?)", (name, balance)
            )
    except sqlite3.IntegrityError:
        raise ValueError("Tên ví đã tồn tại.") from None
    return cur.lastrowid


def update_wallet(conn, wallet_id, name, balance=None):
    name = _clean_name(name, "ví")
    try:
        with conn:
            if balance is None or str(balance).strip() == "":
                conn.execute("UPDATE wallets SET wallet_name = ? WHERE id = ?", (name, wallet_id))
            else:
                conn.execute(
                    "UPDATE wallets SET wallet_name = ?, balance = ? WHERE id = ?",
                    (name, parse_balance(balance), wallet_id),
                )
    except sqlite3.IntegrityError:
        raise ValueError("Tên ví đã tồn tại.") from None


def delete_wallet(conn, wallet_id):
    used = conn.execute(
        "SELECT COUNT(*) FROM transactions WHERE wallet_id = ?", (wallet_id,)
    ).fetchone()[0]
    if used:
        raise ValueError("Ví đang có giao dịch nên không thể xóa.")
    if conn.execute("SELECT COUNT(*) FROM reserves WHERE wallet_id = ?", (wallet_id,)).fetchone()[0]:
        raise ValueError("Ví đang gắn với khoản giữ tiền nên không thể xóa.")
    if conn.execute("SELECT COUNT(*) FROM wallets").fetchone()[0] <= 1:
        raise ValueError("Cần giữ lại ít nhất một ví.")
    with conn:
        conn.execute("DELETE FROM wallets WHERE id = ?", (wallet_id,))


# ----------------------------------------------------------------- danh mục
def list_categories(conn, type_=None):
    if type_ in (INCOME, EXPENSE):
        return conn.execute(
            "SELECT c.*, (SELECT COUNT(*) FROM transactions t WHERE t.category_id = c.id) AS tx_count "
            "FROM categories c WHERE c.type = ? ORDER BY c.id",
            (type_,),
        ).fetchall()
    return conn.execute(
        "SELECT c.*, (SELECT COUNT(*) FROM transactions t WHERE t.category_id = c.id) AS tx_count "
        "FROM categories c ORDER BY c.type DESC, c.id"
    ).fetchall()


def _clean_icon(icon):
    icon = (icon or "").strip()
    return icon[:8] if icon else "🏷️"


def add_category(conn, name, type_, icon=""):
    name = _clean_name(name, "danh mục")
    if type_ not in (INCOME, EXPENSE):
        raise ValueError("Loại danh mục không hợp lệ.")
    try:
        with conn:
            cur = conn.execute(
                "INSERT INTO categories (category_name, type, icon) VALUES (?, ?, ?)",
                (name, type_, _clean_icon(icon)),
            )
    except sqlite3.IntegrityError:
        raise ValueError("Danh mục này đã tồn tại.") from None
    return cur.lastrowid


def update_category(conn, category_id, name, icon=""):
    name = _clean_name(name, "danh mục")
    try:
        with conn:
            conn.execute(
                "UPDATE categories SET category_name = ?, icon = ? WHERE id = ?",
                (name, _clean_icon(icon), category_id),
            )
    except sqlite3.IntegrityError:
        raise ValueError("Danh mục này đã tồn tại.") from None


def delete_category(conn, category_id):
    used = conn.execute(
        "SELECT COUNT(*) FROM transactions WHERE category_id = ?", (category_id,)
    ).fetchone()[0]
    if used:
        raise ValueError(
            "Danh mục đang có giao dịch nên không thể xóa. Hãy sửa hoặc xóa các giao dịch đó trước."
        )
    with conn:
        conn.execute("DELETE FROM categories WHERE id = ?", (category_id,))


# ---------------------------------------------------------------- giao dịch
def _effect(cat_type, amount):
    """Ảnh hưởng của giao dịch lên số dư ví: thu cộng, chi trừ."""
    return amount if cat_type == INCOME else -amount


def _check_refs(conn, category_id, wallet_id):
    category_id = _to_int(category_id, "Vui lòng chọn danh mục.")
    wallet_id = _to_int(wallet_id, "Vui lòng chọn ví.")
    cat = conn.execute("SELECT * FROM categories WHERE id = ?", (category_id,)).fetchone()
    if cat is None:
        raise ValueError("Danh mục không tồn tại.")
    if conn.execute("SELECT 1 FROM wallets WHERE id = ?", (wallet_id,)).fetchone() is None:
        raise ValueError("Ví không tồn tại.")
    return cat, category_id, wallet_id


def get_transaction(conn, tx_id):
    return conn.execute(
        "SELECT t.*, c.category_name, c.type, c.icon, w.wallet_name "
        "FROM transactions t JOIN categories c ON c.id = t.category_id "
        "JOIN wallets w ON w.id = t.wallet_id WHERE t.id = ?",
        (tx_id,),
    ).fetchone()


def add_transaction(conn, amount, date_value, note, category_id, wallet_id):
    amount = parse_amount(amount)
    day = parse_date(date_value)
    note = (note or "").strip()[:200]
    cat, category_id, wallet_id = _check_refs(conn, category_id, wallet_id)
    with conn:
        cur = conn.execute(
            "INSERT INTO transactions (amount, date, note, category_id, wallet_id) "
            "VALUES (?, ?, ?, ?, ?)",
            (amount, day, note, category_id, wallet_id),
        )
        conn.execute(
            "UPDATE wallets SET balance = balance + ? WHERE id = ?",
            (_effect(cat["type"], amount), wallet_id),
        )
    return cur.lastrowid


def update_transaction(conn, tx_id, amount, date_value, note, category_id, wallet_id):
    old = get_transaction(conn, tx_id)
    if old is None:
        raise ValueError("Không tìm thấy giao dịch.")
    amount = parse_amount(amount)
    day = parse_date(date_value)
    note = (note or "").strip()[:200]
    cat, category_id, wallet_id = _check_refs(conn, category_id, wallet_id)
    with conn:
        # hoàn lại ảnh hưởng cũ rồi áp dụng ảnh hưởng mới
        conn.execute(
            "UPDATE wallets SET balance = balance - ? WHERE id = ?",
            (_effect(old["type"], old["amount"]), old["wallet_id"]),
        )
        conn.execute(
            "UPDATE wallets SET balance = balance + ? WHERE id = ?",
            (_effect(cat["type"], amount), wallet_id),
        )
        conn.execute(
            "UPDATE transactions SET amount = ?, date = ?, note = ?, category_id = ?, wallet_id = ? "
            "WHERE id = ?",
            (amount, day, note, category_id, wallet_id, tx_id),
        )


def delete_transaction(conn, tx_id):
    old = get_transaction(conn, tx_id)
    if old is None:
        raise ValueError("Không tìm thấy giao dịch.")
    with conn:
        conn.execute("DELETE FROM transactions WHERE id = ?", (tx_id,))
        conn.execute(
            "UPDATE wallets SET balance = balance - ? WHERE id = ?",
            (_effect(old["type"], old["amount"]), old["wallet_id"]),
        )


def _like(text):
    return "%" + text.replace("\\", "\\\\").replace("%", r"\%").replace("_", r"\_") + "%"


def _where(filters):
    """Tạo mệnh đề WHERE từ bộ lọc; bỏ qua giá trị không hợp lệ."""
    where, params = [], []
    q = (filters.get("q") or "").strip()
    if q:
        where.append(
            "(t.note LIKE ? ESCAPE '\\' OR c.category_name LIKE ? ESCAPE '\\')"
        )
        params += [_like(q), _like(q)]
    if filters.get("type") in (INCOME, EXPENSE):
        where.append("c.type = ?")
        params.append(filters["type"])
    for key, column in (("category_id", "t.category_id"), ("wallet_id", "t.wallet_id")):
        value = filters.get(key)
        if value and str(value).isdigit():
            where.append(f"{column} = ?")
            params.append(int(value))
    for key, op in (("date_from", ">="), ("date_to", "<=")):
        value = filters.get(key)
        if value:
            try:
                params.append(parse_date(value))
            except ValueError:
                continue
            where.append(f"t.date {op} ?")
    for key, op in (("min_amount", ">="), ("max_amount", "<=")):
        value = filters.get(key)
        if value:
            try:
                params.append(parse_amount(value))
            except ValueError:
                continue
            where.append(f"t.amount {op} ?")
    return (" WHERE " + " AND ".join(where)) if where else "", params


_BASE = (
    "FROM transactions t JOIN categories c ON c.id = t.category_id "
    "JOIN wallets w ON w.id = t.wallet_id"
)


def search_transactions(conn, filters=None, limit=None, offset=0):
    clause, params = _where(filters or {})
    sql = (
        "SELECT t.*, c.category_name, c.type, c.icon, w.wallet_name "
        + _BASE
        + clause
        + " ORDER BY t.date DESC, t.id DESC LIMIT ? OFFSET ?"
    )
    return conn.execute(sql, params + [-1 if limit is None else limit, offset]).fetchall()


def transaction_totals(conn, filters=None):
    """Số giao dịch, tổng thu, tổng chi của kết quả lọc."""
    clause, params = _where(filters or {})
    row = conn.execute(
        "SELECT COUNT(*) AS n, "
        "COALESCE(SUM(CASE WHEN c.type = 'income' THEN t.amount END), 0) AS income, "
        "COALESCE(SUM(CASE WHEN c.type = 'expense' THEN t.amount END), 0) AS expense "
        + _BASE
        + clause,
        params,
    ).fetchone()
    return {"count": row["n"], "income": row["income"], "expense": row["expense"]}


# ---------------------------------------------------------------- thống kê
def summary(conn, month_year):
    start, end = month_bounds(month_year)
    row = conn.execute(
        "SELECT "
        "COALESCE(SUM(CASE WHEN c.type = 'income' THEN t.amount END), 0) AS income, "
        "COALESCE(SUM(CASE WHEN c.type = 'expense' THEN t.amount END), 0) AS expense "
        "FROM transactions t JOIN categories c ON c.id = t.category_id "
        "WHERE t.date >= ? AND t.date < ?",
        (start, end),
    ).fetchone()
    return {
        "income": row["income"],
        "expense": row["expense"],
        "net": row["income"] - row["expense"],
    }


def expense_by_category(conn, month_year):
    start, end = month_bounds(month_year)
    rows = conn.execute(
        "SELECT c.id, c.category_name, c.icon, SUM(t.amount) AS total "
        "FROM transactions t JOIN categories c ON c.id = t.category_id "
        "WHERE c.type = 'expense' AND t.date >= ? AND t.date < ? "
        "GROUP BY c.id ORDER BY total DESC",
        (start, end),
    ).fetchall()
    grand = sum(r["total"] for r in rows)
    return [
        {
            "id": r["id"],
            "name": r["category_name"],
            "icon": r["icon"],
            "total": r["total"],
            "percent": round(r["total"] * 100 / grand, 1) if grand else 0,
        }
        for r in rows
    ]


def monthly_totals(conn, end_month, months=6):
    """Tổng thu/chi của `months` tháng liên tiếp, kết thúc ở `end_month`."""
    first = shift_month(end_month, -(months - 1))
    start, _ = month_bounds(first)
    _, end = month_bounds(end_month)
    rows = conn.execute(
        "SELECT substr(t.date, 1, 7) AS m, "
        "COALESCE(SUM(CASE WHEN c.type = 'income' THEN t.amount END), 0) AS income, "
        "COALESCE(SUM(CASE WHEN c.type = 'expense' THEN t.amount END), 0) AS expense "
        "FROM transactions t JOIN categories c ON c.id = t.category_id "
        "WHERE t.date >= ? AND t.date < ? GROUP BY m",
        (start, end),
    ).fetchall()
    found = {r["m"]: r for r in rows}
    result = []
    for i in range(months):
        m = shift_month(first, i)
        r = found.get(m)
        result.append(
            {
                "month": m,
                "label": f"{int(m[5:7])}/{m[2:4]}",
                "income": r["income"] if r else 0,
                "expense": r["expense"] if r else 0,
            }
        )
    return result


# ----------------------------------------------------------------- ngân sách
def _level(percent):
    if percent >= 100:
        return "over"
    if percent >= WARN_PERCENT:
        return "warn"
    return "ok"


def set_budget(conn, category_id, amount_limit, month_year):
    """Đặt hạn mức cho một danh mục chi (hoặc cả tháng nếu category_id trống)."""
    limit = parse_amount(amount_limit)
    if not MONTH_RE.match(month_year or ""):
        raise ValueError("Tháng không hợp lệ.")
    cat_id = None
    if category_id not in (None, "", "0", "total"):
        cat_id = _to_int(category_id, "Danh mục không hợp lệ.")
        cat = conn.execute("SELECT type FROM categories WHERE id = ?", (cat_id,)).fetchone()
        if cat is None or cat["type"] != EXPENSE:
            raise ValueError("Chỉ đặt ngân sách cho danh mục chi tiêu.")
    with conn:
        if cat_id is None:
            row = conn.execute(
                "SELECT id FROM budgets WHERE category_id IS NULL AND month_year = ?",
                (month_year,),
            ).fetchone()
        else:
            row = conn.execute(
                "SELECT id FROM budgets WHERE category_id = ? AND month_year = ?",
                (cat_id, month_year),
            ).fetchone()
        if row:
            conn.execute("UPDATE budgets SET amount_limit = ? WHERE id = ?", (limit, row["id"]))
            return row["id"]
        cur = conn.execute(
            "INSERT INTO budgets (category_id, amount_limit, month_year) VALUES (?, ?, ?)",
            (cat_id, limit, month_year),
        )
        return cur.lastrowid


def delete_budget(conn, budget_id):
    with conn:
        conn.execute("DELETE FROM budgets WHERE id = ?", (budget_id,))


def copy_budgets(conn, from_month, to_month):
    """Chép các hạn mức chưa có từ tháng trước sang tháng này; trả về số dòng đã chép."""
    copied = 0
    rows = conn.execute(
        "SELECT category_id, amount_limit FROM budgets WHERE month_year = ?", (from_month,)
    ).fetchall()
    with conn:
        for r in rows:
            exists = conn.execute(
                "SELECT 1 FROM budgets WHERE month_year = ? AND category_id IS ?",
                (to_month, r["category_id"]),
            ).fetchone()
            if exists:
                continue
            conn.execute(
                "INSERT INTO budgets (category_id, amount_limit, month_year) VALUES (?, ?, ?)",
                (r["category_id"], r["amount_limit"], to_month),
            )
            copied += 1
    return copied


def budget_status(conn, month_year):
    """Tình hình dùng ngân sách của một tháng, mục dùng nhiều nhất xếp trước."""
    start, end = month_bounds(month_year)
    rows = conn.execute(
        "SELECT b.id, b.category_id, b.amount_limit, c.category_name, c.icon "
        "FROM budgets b LEFT JOIN categories c ON c.id = b.category_id "
        "WHERE b.month_year = ?",
        (month_year,),
    ).fetchall()
    result = []
    for r in rows:
        if r["category_id"] is None:
            spent = conn.execute(
                "SELECT COALESCE(SUM(t.amount), 0) FROM transactions t "
                "JOIN categories c ON c.id = t.category_id "
                "WHERE c.type = 'expense' AND t.date >= ? AND t.date < ?",
                (start, end),
            ).fetchone()[0]
            label, icon = "Tổng chi tiêu cả tháng", "🧾"
        else:
            spent = conn.execute(
                "SELECT COALESCE(SUM(amount), 0) FROM transactions "
                "WHERE category_id = ? AND date >= ? AND date < ?",
                (r["category_id"], start, end),
            ).fetchone()[0]
            label, icon = r["category_name"], r["icon"]
        percent = int(spent * 100 / r["amount_limit"])
        result.append(
            {
                "id": r["id"],
                "category_id": r["category_id"],
                "label": label,
                "icon": icon,
                "limit": r["amount_limit"],
                "spent": spent,
                "remaining": r["amount_limit"] - spent,
                "percent": percent,
                "bar_percent": min(percent, 100),
                "level": _level(percent),
            }
        )
    result.sort(key=lambda s: (-s["percent"], s["label"]))
    return result


def budget_warnings(conn, category_id, day):
    """Câu cảnh báo cho ngân sách liên quan tới một khoản chi vừa ghi."""
    messages = []
    for s in budget_status(conn, day[:7]):
        if s["category_id"] not in (None, category_id) or s["level"] == "ok":
            continue
        if s["level"] == "over":
            messages.append(
                f"«{s['label']}» đã vượt hạn mức {_money(-s['remaining'])} "
                f"({s['percent']}% hạn mức)."
            )
        else:
            messages.append(
                f"«{s['label']}» đã dùng {s['percent']}% hạn mức, còn lại {_money(s['remaining'])}."
            )
    return messages


def _money(n):
    return f"{n:,}".replace(",", ".") + " ₫"


def balance_warnings(conn, wallet_id, show_wallet=True):
    """Cảnh báo sau khi chi: ví bị âm, hoặc đã chi vào phần tiền đang giữ."""
    wallet = get_wallet(conn, wallet_id)
    if wallet is None:
        return []
    who = f"Ví «{wallet['wallet_name']}»" if show_wallet else "Số dư hiện tại"
    if wallet["balance"] < 0:
        return [f"{who} đang âm {_money(-wallet['balance'])}: khoản chi vừa rồi vượt quá số dư."]
    if wallet["available"] < 0:
        names = ", ".join(
            f"«{r['name']}»"
            for r in conn.execute(
                "SELECT name FROM reserves WHERE wallet_id = ? AND status = 'active' "
                "AND held_amount > 0 ORDER BY id",
                (wallet_id,),
            )
        )
        return [
            f"{who} còn {_money(wallet['balance'])} nhưng {_money(wallet['held'])} đang giữ cho "
            f"{names}. Khoản chi vừa rồi đã dùng vào tiền giữ (thiếu {_money(-wallet['available'])})."
        ]
    return []


# ------------------------------------------------------------------ giữ tiền
RESERVE_SOON_DAYS = 7  # còn từ ngần này ngày mà chưa đủ tiền thì cảnh báo


def _due_days(due_date, today):
    if not due_date:
        return None
    return (date.fromisoformat(due_date) - today).days


def _reserve_view(row, today):
    target, held = row["target_amount"], row["held_amount"]
    missing = max(target - held, 0)
    days = _due_days(row["due_date"], today)
    if row["status"] == "paid":
        level, message = "paid", "Đã thanh toán"
    elif days is not None and days < 0:
        level = "overdue"
        tail = "đã giữ đủ, hãy thanh toán" if held >= target else f"còn thiếu {_money(missing)}"
        message = f"Quá hạn {-days} ngày · {tail}"
    elif held >= target:
        level = "funded"
        message = "Đã giữ đủ tiền"
        if days is not None:
            message += " · hạn hôm nay" if days == 0 else f" · còn {days} ngày"
    elif days is not None and days <= RESERVE_SOON_DAYS:
        level = "soon"
        when = "Hạn hôm nay" if days == 0 else f"Còn {days} ngày"
        message = f"{when} · còn thiếu {_money(missing)}"
    else:
        level = "ok"
        message = f"Còn thiếu {_money(missing)}"
        if days is not None:
            message += f" · còn {days} ngày"
    percent = int(held * 100 / target)
    return {
        "id": row["id"],
        "name": row["name"],
        "target": target,
        "held": held,
        "missing": missing,
        "percent": percent,
        "bar_percent": min(percent, 100),
        "due_date": row["due_date"],
        "days_left": days,
        "wallet_id": row["wallet_id"],
        "wallet_name": row["wallet_name"],
        "note": row["note"],
        "status": row["status"],
        "level": level,
        "message": message,
    }


def list_reserves(conn, status="active", today=None):
    """Các khoản giữ tiền; khoản gấp nhất xếp trước."""
    today = today or date.today()
    rows = conn.execute(
        "SELECT r.*, w.wallet_name FROM reserves r JOIN wallets w ON w.id = r.wallet_id "
        "WHERE r.status = ?",
        (status,),
    ).fetchall()
    items = [_reserve_view(r, today) for r in rows]
    if status == "paid":
        return sorted(items, key=lambda i: -i["id"])
    rank = {"overdue": 0, "soon": 1, "ok": 2, "funded": 2}
    return sorted(
        items, key=lambda i: (rank[i["level"]], i["due_date"] or "9999-12-31", i["name"])
    )


def _active_reserve(conn, reserve_id):
    row = conn.execute("SELECT * FROM reserves WHERE id = ?", (reserve_id,)).fetchone()
    if row is None:
        raise ValueError("Không tìm thấy khoản giữ tiền.")
    if row["status"] != "active":
        raise ValueError("Khoản này đã thanh toán.")
    return row


def _clean_reserve_name(name):
    name = (name or "").strip()
    if not name:
        raise ValueError("Vui lòng nhập tên khoản cần giữ tiền (ví dụ: Học phí kỳ 2).")
    if len(name) > 60:
        raise ValueError("Tên khoản giữ tiền tối đa 60 ký tự.")
    return name


def _optional_date(value):
    return parse_date(value) if (value or "").strip() else None


def _check_can_hold(conn, wallet_id, amount):
    wallet = get_wallet(conn, wallet_id)
    available = max(wallet["available"], 0)
    if amount > available:
        raise ValueError(
            f"Ví «{wallet['wallet_name']}» chỉ còn {_money(available)} khả dụng "
            "(chưa tính số tiền đang giữ cho các khoản khác)."
        )


def add_reserve(conn, name, target, due_date, wallet_id, note="", hold_now=""):
    name = _clean_reserve_name(name)
    target = parse_amount(target)
    due = _optional_date(due_date)
    wallet_id = _to_int(wallet_id, "Vui lòng chọn ví.")
    if get_wallet(conn, wallet_id) is None:
        raise ValueError("Ví không tồn tại.")
    initial = 0
    if str(hold_now or "").strip():
        initial = parse_amount(hold_now)
        if initial > target:
            raise ValueError("Số tiền giữ ngay không được lớn hơn số tiền cần.")
        _check_can_hold(conn, wallet_id, initial)
    with conn:
        cur = conn.execute(
            "INSERT INTO reserves (name, target_amount, held_amount, due_date, wallet_id, note) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (name, target, initial, due, wallet_id, (note or "").strip()[:200]),
        )
    return cur.lastrowid


def update_reserve(conn, reserve_id, name, target, due_date, note=""):
    row = _active_reserve(conn, reserve_id)
    name = _clean_reserve_name(name)
    target = parse_amount(target)
    if target < row["held_amount"]:
        raise ValueError(
            f"Số tiền cần không được nhỏ hơn số đã giữ ({_money(row['held_amount'])}). "
            "Hãy bỏ giữ bớt trước."
        )
    with conn:
        conn.execute(
            "UPDATE reserves SET name = ?, target_amount = ?, due_date = ?, note = ? WHERE id = ?",
            (name, target, _optional_date(due_date), (note or "").strip()[:200], reserve_id),
        )


def hold_money(conn, reserve_id, amount):
    """Giữ thêm tiền cho khoản này (lấy từ phần khả dụng của ví)."""
    row = _active_reserve(conn, reserve_id)
    amount = parse_amount(amount)
    need = row["target_amount"] - row["held_amount"]
    if need <= 0:
        raise ValueError("Khoản này đã giữ đủ tiền.")
    if amount > need:
        raise ValueError(f"Khoản này chỉ cần giữ thêm tối đa {_money(need)}.")
    _check_can_hold(conn, row["wallet_id"], amount)
    with conn:
        conn.execute(
            "UPDATE reserves SET held_amount = held_amount + ? WHERE id = ?", (amount, reserve_id)
        )


def release_money(conn, reserve_id, amount):
    """Bỏ giữ bớt tiền, tiền trở lại phần khả dụng của ví."""
    row = _active_reserve(conn, reserve_id)
    amount = parse_amount(amount)
    if amount > row["held_amount"]:
        raise ValueError(f"Khoản này mới giữ {_money(row['held_amount'])}.")
    with conn:
        conn.execute(
            "UPDATE reserves SET held_amount = held_amount - ? WHERE id = ?", (amount, reserve_id)
        )


def delete_reserve(conn, reserve_id):
    """Xóa khoản giữ tiền; nếu đang giữ thì tiền được nhả lại cho ví."""
    with conn:
        conn.execute("DELETE FROM reserves WHERE id = ?", (reserve_id,))


def pay_reserve(conn, reserve_id, amount, date_value, category_id):
    """Thanh toán thật: ghi một khoản chi vào ví và nhả phần tiền đang giữ."""
    row = _active_reserve(conn, reserve_id)
    amount = parse_amount(amount)
    day = parse_date(date_value)
    cat = conn.execute(
        "SELECT * FROM categories WHERE id = ?", (_to_int(category_id, "Vui lòng chọn danh mục."),)
    ).fetchone()
    if cat is None or cat["type"] != EXPENSE:
        raise ValueError("Hãy chọn một danh mục chi tiêu.")
    with conn:
        cur = conn.execute(
            "INSERT INTO transactions (amount, date, note, category_id, wallet_id) "
            "VALUES (?, ?, ?, ?, ?)",
            (amount, day, f"Thanh toán: {row['name']}"[:200], cat["id"], row["wallet_id"]),
        )
        conn.execute(
            "UPDATE wallets SET balance = balance - ? WHERE id = ?", (amount, row["wallet_id"])
        )
        conn.execute(
            "UPDATE reserves SET status = 'paid', held_amount = 0, paid_tx_id = ? WHERE id = ?",
            (cur.lastrowid, reserve_id),
        )
    return cur.lastrowid


# ------------------------------------------------------------------- xuất CSV
def _csv_safe(text):
    """Tránh Excel hiểu nhầm ô bắt đầu bằng = + - @ là công thức."""
    return "'" + text if text and text[0] in "=+-@" else text


def transactions_to_csv(rows):
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["Ngày", "Loại", "Danh mục", "Ví", "Số tiền (VND)", "Ghi chú"])
    for r in rows:
        writer.writerow(
            [
                r["date"],
                "Thu" if r["type"] == INCOME else "Chi",
                _csv_safe(r["category_name"]),
                _csv_safe(r["wallet_name"]),
                r["amount"],
                _csv_safe(r["note"]),
            ]
        )
    return "\ufeff" + buf.getvalue()  # BOM để Excel đọc đúng tiếng Việt
