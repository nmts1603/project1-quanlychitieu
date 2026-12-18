"""Nạp dữ liệu mẫu để xem thử giao diện (chỉ chạy khi chưa có giao dịch nào).

Chạy:  python seed_demo.py          (bản đầy đủ, ghi vào expense.db)
       python seed_demo.py tuan3    (bản demo tuần 3, ghi vào expense_tuan3.db)
"""
import os
import random
import sys
from datetime import date, timedelta

import db
import services as s

WEEK3 = "tuan3" in sys.argv  # python seed_demo.py tuan3 -> dữ liệu cho bản demo tuần 3
ROOT = os.path.dirname(os.path.abspath(__file__))
PATH = os.path.join(ROOT, "expense_tuan3.db" if WEEK3 else "expense.db")


def main():
    conn = db.connect(PATH)
    db.init_db(conn)
    if s.transaction_totals(conn)["count"]:
        print("CSDL đã có giao dịch, bỏ qua dữ liệu mẫu.")
        return
    random.seed(7)
    wallet = s.list_wallets(conn)[0]["id"]
    momo = wallet if WEEK3 else s.add_wallet(conn, "Ví MoMo", "300000")
    cat = {
        r["category_name"]: r["id"]
        for r in conn.execute("SELECT id, category_name FROM categories")
    }
    this_month = s.current_month()
    for back in (2, 1, 0):
        month = s.shift_month(this_month, -back)
        last_day = 28 if back else min(date.today().day, 28)
        s.add_transaction(conn, "3000000", f"{month}-01", "Gia đình gửi", cat["Gia đình gửi"], wallet)
        s.add_transaction(conn, "1200000", f"{month}-05", "Làm thêm", cat["Lương / Làm thêm"], wallet)
        for day in range(2, last_day + 1, 2):
            name, low, high, note = random.choice(
                [
                    ("Ăn uống", 25000, 70000, "Cơm trưa"),
                    ("Ăn uống", 20000, 45000, "Cà phê, trà sữa"),
                    ("Đi lại", 10000, 60000, "Xe buýt / Grab"),
                    ("Học tập", 30000, 250000, "Photo giáo trình"),
                    ("Giải trí", 50000, 200000, "Xem phim"),
                    ("Mua sắm", 80000, 400000, "Đồ dùng"),
                ]
            )
            amount = random.randrange(low, high, 5000)
            w = momo if name == "Giải trí" else wallet
            s.add_transaction(conn, str(amount), f"{month}-{day:02d}", note, cat[name], w)
        s.add_transaction(conn, "350000", f"{month}-03", "Tiền điện nước", cat["Hóa đơn"], wallet)
    if not WEEK3:
        s.set_budget(conn, cat["Ăn uống"], "1200000", this_month)
        s.set_budget(conn, cat["Giải trí"], "300000", this_month)
        s.set_budget(conn, "", "3500000", this_month)
        # Giữ tiền cho các khoản quan trọng sắp đến hạn
        today = date.today()
        for name, target, days, hold in (
            ("Học phí kỳ tới", "7500000", 21, "2500000"),
            ("Tiền điện nước", "400000", 4, "150000"),
        ):
            try:
                s.add_reserve(
                    conn, name, target, (today + timedelta(days=days)).isoformat(),
                    wallet, "", hold,
                )
            except ValueError as exc:  # ví ít tiền thì bỏ qua phần giữ ngay
                print("Bỏ qua khoản giữ tiền mẫu:", exc)
    print("Đã nạp dữ liệu mẫu cho 3 tháng gần nhất.")


if __name__ == "__main__":
    main()
