"""Ứng dụng web quản lý chi tiêu cá nhân (Flask + SQLite).

Chạy:  python app.py   rồi mở http://127.0.0.1:5000
"""
import os
from datetime import date

from flask import (
    Flask,
    Response,
    abort,
    flash,
    redirect,
    render_template,
    request,
    url_for,
)

import db
import services

PER_PAGE = 15
# Các trang thuộc tuần 4 trở đi, bị ẩn khi chạy bản demo tuần 3
HIDDEN_IN_WEEK3 = {
    "budgets", "budget_delete", "budget_copy", "stats",
    "wallets", "wallet_update", "wallet_delete", "transactions_export",
    "reserves", "reserve_hold", "reserve_release", "reserve_update",
    "reserve_delete", "reserve_pay",
}
FILTER_KEYS = (
    "q", "type", "category_id", "wallet_id",
    "date_from", "date_to", "min_amount", "max_amount",
)


def create_app(config=None):
    app = Flask(__name__)
    app.config["DATABASE"] = os.path.join(app.root_path, "expense.db")
    app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY", "doi-khoa-bi-mat-nay-khi-trien-khai")
    # Bản demo tuần 3: chỉ giao dịch + danh mục (đặt DEMO_WEEK3=1 hoặc chạy demo_tuan3.py)
    app.config["DEMO_WEEK3"] = os.environ.get("DEMO_WEEK3") == "1"
    if config:
        app.config.update(config)

    app.teardown_appcontext(db.close_db)
    with app.app_context():
        conn = db.connect(app.config["DATABASE"])
        db.init_db(conn)
        conn.close()

    # ------------------------------------------------ bộ lọc & hàm cho template
    @app.template_filter("vnd")
    def vnd(value):
        return f"{int(value):,}".replace(",", ".") + " ₫"

    @app.template_filter("dmy")
    def dmy(value):
        y, m, d = value.split("-")
        return f"{d}/{m}/{y}"

    @app.context_processor
    def inject_flags():
        return {"demo": app.config["DEMO_WEEK3"]}

    @app.before_request
    def hide_later_features():
        if app.config["DEMO_WEEK3"] and request.endpoint in HIDDEN_IN_WEEK3:
            abort(404)

    app.jinja_env.globals.update(
        shift_month=services.shift_month,
        month_label=services.month_label,
    )

    def safe_next(target, default):
        """Chỉ cho phép chuyển hướng về đường dẫn nội bộ."""
        if target and target.startswith("/") and not target.startswith("//"):
            return target
        return default

    def get_filters():
        if app.config["DEMO_WEEK3"]:
            return {}
        return {k: request.args.get(k, "").strip() for k in FILTER_KEYS if request.args.get(k)}

    def flash_spending_warnings(conn, tx):
        """Cảnh báo sau khi ghi một khoản chi: vượt số dư / vào tiền đang giữ / vượt ngân sách."""
        if tx["type"] != "expense":
            return
        for message in services.balance_warnings(
            conn, tx["wallet_id"], show_wallet=not app.config["DEMO_WEEK3"]
        ):
            flash(message, "warning")
        for message in services.budget_warnings(conn, tx["category_id"], tx["date"]):
            flash(message, "warning")

    def blank_form(conn):
        wallets = services.list_wallets(conn)
        return {
            "tx_type": "expense",
            "amount": "",
            "date": services.today_str(),
            "note": "",
            "category_id": "",
            "wallet_id": str(wallets[0]["id"]) if wallets else "",
        }

    # ------------------------------------------------------------ tổng quan
    @app.route("/")
    def dashboard():
        conn = db.get_db()
        month = services.parse_month(request.args.get("month"))
        return render_template(
            "dashboard.html",
            month=month,
            summary=services.summary(conn, month),
            total_balance=services.total_balance(conn),
            total_held=services.total_held(conn),
            wallets=services.list_wallets(conn),
            categories=services.list_categories(conn),
            budgets=services.budget_status(conn, month),
            reserves=services.list_reserves(conn),
            recent=services.search_transactions(conn, {}, limit=6),
            form=blank_form(conn),
        )

    # ------------------------------------------------------------ giao dịch
    @app.route("/giao-dich")
    def transactions():
        conn = db.get_db()
        filters = get_filters()
        page = max(request.args.get("page", 1, type=int), 1)
        totals = services.transaction_totals(conn, filters)
        pages = max((totals["count"] + PER_PAGE - 1) // PER_PAGE, 1)
        page = min(page, pages)
        rows = services.search_transactions(
            conn, filters, limit=PER_PAGE, offset=(page - 1) * PER_PAGE
        )
        return render_template(
            "transactions.html",
            rows=rows,
            totals=totals,
            filters=filters,
            page=page,
            pages=pages,
            categories=services.list_categories(conn),
            wallets=services.list_wallets(conn),
        )

    @app.route("/giao-dich/xuat-csv")
    def transactions_export():
        conn = db.get_db()
        rows = services.search_transactions(conn, get_filters())
        filename = f"chi-tieu-{date.today():%Y%m%d}.csv"
        return Response(
            services.transactions_to_csv(rows),
            mimetype="text/csv",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    def render_form(conn, form, mode, tx_id=None, status=200):
        return (
            render_template(
                "transaction_form.html",
                form=form,
                mode=mode,
                tx_id=tx_id,
                categories=services.list_categories(conn),
                wallets=services.list_wallets(conn),
            ),
            status,
        )

    @app.route("/giao-dich/them", methods=["GET", "POST"])
    def transaction_add():
        conn = db.get_db()
        if request.method == "GET":
            return render_form(conn, blank_form(conn), "add")
        try:
            tx_id = services.add_transaction(
                conn,
                request.form.get("amount"),
                request.form.get("date"),
                request.form.get("note"),
                request.form.get("category_id"),
                request.form.get("wallet_id"),
            )
        except ValueError as exc:
            flash(str(exc), "danger")
            return render_form(conn, request.form.to_dict(), "add", status=400)
        tx = services.get_transaction(conn, tx_id)
        flash(
            f"Đã thêm {'khoản thu' if tx['type'] == 'income' else 'khoản chi'} "
            f"{vnd(tx['amount'])} · {tx['category_name']}.",
            "success",
        )
        flash_spending_warnings(conn, tx)
        return redirect(safe_next(request.form.get("next"), url_for("transactions")))

    @app.route("/giao-dich/<int:tx_id>/sua", methods=["GET", "POST"])
    def transaction_edit(tx_id):
        conn = db.get_db()
        tx = services.get_transaction(conn, tx_id)
        if tx is None:
            abort(404)
        if request.method == "GET":
            form = {
                "tx_type": tx["type"],
                "amount": str(tx["amount"]),
                "date": tx["date"],
                "note": tx["note"],
                "category_id": str(tx["category_id"]),
                "wallet_id": str(tx["wallet_id"]),
            }
            return render_form(conn, form, "edit", tx_id)
        try:
            services.update_transaction(
                conn,
                tx_id,
                request.form.get("amount"),
                request.form.get("date"),
                request.form.get("note"),
                request.form.get("category_id"),
                request.form.get("wallet_id"),
            )
        except ValueError as exc:
            flash(str(exc), "danger")
            return render_form(conn, request.form.to_dict(), "edit", tx_id, status=400)
        flash("Đã lưu thay đổi giao dịch.", "success")
        flash_spending_warnings(conn, services.get_transaction(conn, tx_id))
        return redirect(safe_next(request.form.get("next"), url_for("transactions")))

    @app.post("/giao-dich/<int:tx_id>/xoa")
    def transaction_delete(tx_id):
        conn = db.get_db()
        try:
            services.delete_transaction(conn, tx_id)
            flash("Đã xóa giao dịch.", "success")
        except ValueError as exc:
            flash(str(exc), "danger")
        return redirect(safe_next(request.form.get("next"), url_for("transactions")))

    # ------------------------------------------------------------ danh mục
    @app.route("/danh-muc", methods=["GET", "POST"])
    def categories():
        conn = db.get_db()
        if request.method == "POST":
            try:
                services.add_category(
                    conn,
                    request.form.get("name"),
                    request.form.get("type"),
                    request.form.get("icon"),
                )
                flash("Đã thêm danh mục.", "success")
            except ValueError as exc:
                flash(str(exc), "danger")
            return redirect(url_for("categories"))
        return render_template(
            "categories.html",
            expense=services.list_categories(conn, "expense"),
            income=services.list_categories(conn, "income"),
        )

    @app.post("/danh-muc/<int:category_id>/sua")
    def category_update(category_id):
        try:
            services.update_category(
                db.get_db(), category_id, request.form.get("name"), request.form.get("icon")
            )
            flash("Đã cập nhật danh mục.", "success")
        except ValueError as exc:
            flash(str(exc), "danger")
        return redirect(url_for("categories"))

    @app.post("/danh-muc/<int:category_id>/xoa")
    def category_delete(category_id):
        try:
            services.delete_category(db.get_db(), category_id)
            flash("Đã xóa danh mục.", "success")
        except ValueError as exc:
            flash(str(exc), "danger")
        return redirect(url_for("categories"))

    # ------------------------------------------------------------------ ví
    @app.route("/vi", methods=["GET", "POST"])
    def wallets():
        conn = db.get_db()
        if request.method == "POST":
            try:
                services.add_wallet(conn, request.form.get("name"), request.form.get("balance"))
                flash("Đã thêm ví.", "success")
            except ValueError as exc:
                flash(str(exc), "danger")
            return redirect(url_for("wallets"))
        return render_template(
            "wallets.html",
            wallets=services.list_wallets(conn),
            total=services.total_balance(conn),
        )

    @app.post("/vi/<int:wallet_id>/sua")
    def wallet_update(wallet_id):
        try:
            services.update_wallet(
                db.get_db(), wallet_id, request.form.get("name"), request.form.get("balance")
            )
            flash("Đã cập nhật ví.", "success")
        except ValueError as exc:
            flash(str(exc), "danger")
        return redirect(url_for("wallets"))

    @app.post("/vi/<int:wallet_id>/xoa")
    def wallet_delete(wallet_id):
        try:
            services.delete_wallet(db.get_db(), wallet_id)
            flash("Đã xóa ví.", "success")
        except ValueError as exc:
            flash(str(exc), "danger")
        return redirect(url_for("wallets"))

    # ------------------------------------------------------------ giữ tiền
    def reserve_action(action, success, *args):
        try:
            action(db.get_db(), *args)
            flash(success, "success")
        except ValueError as exc:
            flash(str(exc), "danger")
        return redirect(url_for("reserves"))

    @app.route("/giu-tien", methods=["GET", "POST"])
    def reserves():
        conn = db.get_db()
        if request.method == "POST":
            return reserve_action(
                services.add_reserve,
                "Đã thêm khoản giữ tiền.",
                request.form.get("name"),
                request.form.get("target"),
                request.form.get("due_date"),
                request.form.get("wallet_id"),
                request.form.get("note"),
                request.form.get("hold_now"),
            )
        wallets = services.list_wallets(conn)
        return render_template(
            "reserves.html",
            active=services.list_reserves(conn),
            paid=services.list_reserves(conn, status="paid"),
            wallets=wallets,
            expense_categories=services.list_categories(conn, "expense"),
            total_balance=services.total_balance(conn),
            total_held=services.total_held(conn),
            today=services.today_str(),
        )

    @app.post("/giu-tien/<int:reserve_id>/giu")
    def reserve_hold(reserve_id):
        return reserve_action(
            services.hold_money, "Đã giữ thêm tiền.", reserve_id, request.form.get("amount")
        )

    @app.post("/giu-tien/<int:reserve_id>/bo-giu")
    def reserve_release(reserve_id):
        return reserve_action(
            services.release_money,
            "Đã bỏ giữ, tiền trở lại phần khả dụng.",
            reserve_id,
            request.form.get("amount"),
        )

    @app.post("/giu-tien/<int:reserve_id>/sua")
    def reserve_update(reserve_id):
        return reserve_action(
            services.update_reserve,
            "Đã cập nhật khoản giữ tiền.",
            reserve_id,
            request.form.get("name"),
            request.form.get("target"),
            request.form.get("due_date"),
            request.form.get("note"),
        )

    @app.post("/giu-tien/<int:reserve_id>/xoa")
    def reserve_delete(reserve_id):
        return reserve_action(
            services.delete_reserve, "Đã xóa khoản giữ tiền, tiền đã nhả lại cho ví.", reserve_id
        )

    @app.post("/giu-tien/<int:reserve_id>/thanh-toan")
    def reserve_pay(reserve_id):
        conn = db.get_db()
        try:
            tx_id = services.pay_reserve(
                conn,
                reserve_id,
                request.form.get("amount"),
                request.form.get("date"),
                request.form.get("category_id"),
            )
        except ValueError as exc:
            flash(str(exc), "danger")
            return redirect(url_for("reserves"))
        tx = services.get_transaction(conn, tx_id)
        flash(f"Đã ghi nhận thanh toán {vnd(tx['amount'])} · {tx['note']}.", "success")
        flash_spending_warnings(conn, tx)
        return redirect(url_for("reserves"))

    # ------------------------------------------------------------ ngân sách
    @app.route("/ngan-sach", methods=["GET", "POST"])
    def budgets():
        conn = db.get_db()
        month = services.parse_month(request.values.get("month"))
        if request.method == "POST":
            try:
                services.set_budget(
                    conn, request.form.get("category_id"), request.form.get("amount_limit"), month
                )
                flash("Đã lưu hạn mức ngân sách.", "success")
            except ValueError as exc:
                flash(str(exc), "danger")
            return redirect(url_for("budgets", month=month))
        return render_template(
            "budgets.html",
            month=month,
            statuses=services.budget_status(conn, month),
            expense_categories=services.list_categories(conn, "expense"),
        )

    @app.post("/ngan-sach/<int:budget_id>/xoa")
    def budget_delete(budget_id):
        month = services.parse_month(request.form.get("month"))
        services.delete_budget(db.get_db(), budget_id)
        flash("Đã xóa hạn mức.", "success")
        return redirect(url_for("budgets", month=month))

    @app.post("/ngan-sach/chep-thang-truoc")
    def budget_copy():
        month = services.parse_month(request.form.get("month"))
        copied = services.copy_budgets(db.get_db(), services.shift_month(month, -1), month)
        if copied:
            flash(f"Đã chép {copied} hạn mức từ tháng trước.", "success")
        else:
            flash("Không có hạn mức nào mới để chép từ tháng trước.", "info")
        return redirect(url_for("budgets", month=month))

    # ------------------------------------------------------------- thống kê
    @app.route("/thong-ke")
    def stats():
        conn = db.get_db()
        month = services.parse_month(request.args.get("month"))
        by_category = services.expense_by_category(conn, month)
        monthly = services.monthly_totals(conn, month, 6)
        return render_template(
            "stats.html",
            month=month,
            summary=services.summary(conn, month),
            by_category=by_category,
            chart_data={
                "pie": {
                    "labels": [f"{r['icon']} {r['name']}" for r in by_category],
                    "values": [r["total"] for r in by_category],
                },
                "bar": {
                    "labels": [r["label"] for r in monthly],
                    "income": [r["income"] for r in monthly],
                    "expense": [r["expense"] for r in monthly],
                },
            },
        )

    @app.errorhandler(404)
    def not_found(_e):
        return render_template("404.html"), 404

    return app


if __name__ == "__main__":
    create_app().run(debug=True)
