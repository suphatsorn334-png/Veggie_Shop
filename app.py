import os
import sqlite3
from datetime import datetime
from functools import wraps
from flask import Flask, render_template, request, redirect, url_for, flash, session, g, abort
from werkzeug.security import generate_password_hash, check_password_hash

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "change-this-secret-key")
DATABASE = os.path.join(app.root_path, "database.db")

DEFAULT_PRODUCTS = [
    ("ผักกาดขาว", 25.00, 50, "ผักสดกรอบ เหมาะสำหรับทำแกงจืดและผัด"),
    ("คะน้าฮ่องกง", 30.00, 40, "คะน้าก้านกรอบ ใบเขียวสด"),
    ("ผักสลัดกรีนโอ๊ค", 45.00, 30, "ผักสลัดใบหยิก สดใหม่"),
    ("กะหล่ำปลี", 20.00, 60, "กะหล่ำปลีสด ใช้ประกอบอาหารได้หลากหลาย"),
    ("ผักบุ้งจีน", 15.00, 80, "ผักบุ้งจีนสด เหมาะสำหรับผัด")
]

def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(DATABASE)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
    return g.db

@app.teardown_appcontext
def close_db(error=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()

def init_db():
    db = sqlite3.connect(DATABASE)
    db.execute("PRAGMA foreign_keys = ON")
    db.executescript("""
    CREATE TABLE IF NOT EXISTS products (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        price REAL NOT NULL,
        stock INTEGER NOT NULL DEFAULT 0,
        description TEXT DEFAULT ''
    );
    CREATE TABLE IF NOT EXISTS orders (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        customer_name TEXT NOT NULL,
        phone TEXT DEFAULT '',
        address TEXT DEFAULT '',
        payment_method TEXT NOT NULL,
        total REAL NOT NULL,
        status TEXT NOT NULL DEFAULT 'รอจัดส่ง',
        created_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS order_items (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        order_id INTEGER NOT NULL,
        product_id INTEGER,
        product_name TEXT NOT NULL,
        price REAL NOT NULL,
        quantity INTEGER NOT NULL,
        FOREIGN KEY(order_id) REFERENCES orders(id) ON DELETE CASCADE,
        FOREIGN KEY(product_id) REFERENCES products(id) ON DELETE SET NULL
    );
    CREATE TABLE IF NOT EXISTS admins (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        username TEXT UNIQUE NOT NULL,
        password_hash TEXT NOT NULL
    );
    """)
    count = db.execute("SELECT COUNT(*) FROM products").fetchone()[0]
    if count == 0:
        db.executemany(
            "INSERT INTO products (name, price, stock, description) VALUES (?, ?, ?, ?)",
            DEFAULT_PRODUCTS
        )
    admin = db.execute("SELECT id FROM admins WHERE username = ?", ("admin",)).fetchone()
    if not admin:
        db.execute(
            "INSERT INTO admins (username, password_hash) VALUES (?, ?)",
            ("admin", generate_password_hash("admin123"))
        )
    db.commit()
    db.close()

def admin_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not session.get("admin_id"):
            return redirect(url_for("admin_login"))
        return view(*args, **kwargs)
    return wrapped

@app.template_filter("money")
def money(value):
    return f"{float(value or 0):,.2f}"

@app.context_processor
def inject_cart_count():
    cart = session.get("cart", {})
    return {"cart_count": sum(int(q) for q in cart.values())}

@app.route("/")
def index():
    products = get_db().execute("SELECT * FROM products ORDER BY id").fetchall()
    return render_template("index.html", products=products)

@app.route("/products")
def products():
    items = get_db().execute("SELECT * FROM products ORDER BY id").fetchall()
    return render_template("products.html", products=items)

@app.route("/cart")
def cart():
    db = get_db()
    cart_data = session.get("cart", {})
    items, total = [], 0
    for product_id, quantity in cart_data.items():
        product = db.execute("SELECT * FROM products WHERE id = ?", (product_id,)).fetchone()
        if product:
            subtotal = product["price"] * int(quantity)
            items.append({"product": product, "quantity": int(quantity), "subtotal": subtotal})
            total += subtotal
    return render_template("cart.html", items=items, total=total)

@app.post("/cart/add/<int:product_id>")
def add_to_cart(product_id):
    product = get_db().execute("SELECT * FROM products WHERE id = ?", (product_id,)).fetchone()
    if not product:
        abort(404)
    if product["stock"] <= 0:
        flash("สินค้าหมดชั่วคราว", "error")
        return redirect(request.referrer or url_for("index"))
    cart_data = session.get("cart", {})
    key = str(product_id)
    current = int(cart_data.get(key, 0))
    if current >= product["stock"]:
        flash("จำนวนสินค้าในตะกร้าเกินสต็อกที่มี", "error")
    else:
        cart_data[key] = current + 1
        session["cart"] = cart_data
        flash("เพิ่มสินค้าลงตะกร้าแล้ว", "success")
    return redirect(request.referrer or url_for("index"))

@app.post("/cart/update")
def update_cart():
    db = get_db()
    new_cart = {}
    for key, value in request.form.items():
        if key.startswith("qty_"):
            product_id = key[4:]
            try:
                quantity = int(value)
            except ValueError:
                quantity = 0
            product = db.execute("SELECT stock FROM products WHERE id = ?", (product_id,)).fetchone()
            if product and 0 < quantity <= product["stock"]:
                new_cart[product_id] = quantity
    session["cart"] = new_cart
    flash("ปรับปรุงตะกร้าแล้ว", "success")
    return redirect(url_for("cart"))

@app.post("/cart/remove/<int:product_id>")
def remove_from_cart(product_id):
    cart_data = session.get("cart", {})
    cart_data.pop(str(product_id), None)
    session["cart"] = cart_data
    return redirect(url_for("cart"))

@app.route("/checkout", methods=["GET", "POST"])
def checkout():
    cart_data = session.get("cart", {})
    if not cart_data:
        flash("กรุณาเลือกสินค้าก่อนสั่งซื้อ", "error")
        return redirect(url_for("products"))
    db = get_db()
    items, total = [], 0
    for product_id, quantity in cart_data.items():
        product = db.execute("SELECT * FROM products WHERE id = ?", (product_id,)).fetchone()
        if product:
            subtotal = product["price"] * int(quantity)
            items.append({"product": product, "quantity": int(quantity), "subtotal": subtotal})
            total += subtotal
    if request.method == "POST":
        customer_name = request.form.get("customer_name", "").strip()
        phone = request.form.get("phone", "").strip()
        address = request.form.get("address", "").strip()
        payment_method = request.form.get("payment_method", "ชำระเงินปลายทาง")
        if not customer_name or not items:
            flash("กรุณากรอกชื่อผู้รับสินค้า", "error")
            return render_template("checkout.html", items=items, total=total)
        try:
            for item in items:
                latest = db.execute("SELECT stock FROM products WHERE id = ?", (item["product"]["id"],)).fetchone()
                if not latest or latest["stock"] < item["quantity"]:
                    raise ValueError(f"สินค้า {item['product']['name']} มีจำนวนไม่เพียงพอ")
            cursor = db.execute(
                "INSERT INTO orders (customer_name, phone, address, payment_method, total, status, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (customer_name, phone, address, payment_method, total, "รอจัดส่ง", datetime.now().strftime("%d/%m/%Y %H:%M"))
            )
            order_id = cursor.lastrowid
            for item in items:
                p = item["product"]
                db.execute(
                    "INSERT INTO order_items (order_id, product_id, product_name, price, quantity) VALUES (?, ?, ?, ?, ?)",
                    (order_id, p["id"], p["name"], p["price"], item["quantity"])
                )
                db.execute("UPDATE products SET stock = stock - ? WHERE id = ?", (item["quantity"], p["id"]))
            db.commit()
            session["cart"] = {}
            return redirect(url_for("receipt", order_id=order_id))
        except ValueError as exc:
            db.rollback()
            flash(str(exc), "error")
    return render_template("checkout.html", items=items, total=total)

@app.route("/receipt/<int:order_id>")
def receipt(order_id):
    db = get_db()
    order = db.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
    if not order:
        abort(404)
    items = db.execute("SELECT * FROM order_items WHERE order_id = ?", (order_id,)).fetchall()
    return render_template("receipt.html", order=order, items=items)

@app.route("/admin/login", methods=["GET", "POST"])
def admin_login():
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        admin = get_db().execute("SELECT * FROM admins WHERE username = ?", (username,)).fetchone()
        if admin and check_password_hash(admin["password_hash"], password):
            session["admin_id"] = admin["id"]
            session["admin_username"] = admin["username"]
            return redirect(url_for("admin_dashboard"))
        flash("ชื่อผู้ใช้หรือรหัสผ่านไม่ถูกต้อง", "error")
    return render_template("login.html")

@app.route("/admin/logout")
def admin_logout():
    session.clear()
    return redirect(url_for("index"))

@app.route("/admin")
@admin_required
def admin_dashboard():
    db = get_db()
    products = db.execute("SELECT * FROM products ORDER BY id").fetchall()
    orders = db.execute("SELECT * FROM orders ORDER BY id DESC LIMIT 8").fetchall()
    sales = db.execute("SELECT COALESCE(SUM(total), 0) FROM orders").fetchone()[0]
    order_count = db.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
    return render_template("admin.html", products=products, orders=orders, sales=sales, order_count=order_count)

@app.post("/admin/product/add")
@admin_required
def add_product():
    name = request.form.get("name", "").strip()
    try:
        price = float(request.form.get("price", "0"))
        stock = int(request.form.get("stock", "0"))
    except ValueError:
        flash("กรุณากรอกราคาและจำนวนสินค้าให้ถูกต้อง", "error")
        return redirect(url_for("admin_dashboard"))
    if name and price >= 0 and stock >= 0:
        get_db().execute(
            "INSERT INTO products (name, price, stock, description) VALUES (?, ?, ?, ?)",
            (name, price, stock, request.form.get("description", "").strip())
        )
        get_db().commit()
        flash("เพิ่มสินค้าแล้ว", "success")
    return redirect(url_for("admin_dashboard"))

@app.post("/admin/product/update/<int:product_id>")
@admin_required
def update_product(product_id):
    name = request.form.get("name", "").strip()
    try:
        price = float(request.form.get("price", "0"))
        stock = int(request.form.get("stock", "0"))
    except ValueError:
        flash("ข้อมูลราคา/สต็อกไม่ถูกต้อง", "error")
        return redirect(url_for("admin_dashboard"))
    get_db().execute(
        "UPDATE products SET name=?, price=?, stock=?, description=? WHERE id=?",
        (name, price, stock, request.form.get("description", ""), product_id)
    )
    get_db().commit()
    flash("แก้ไขสินค้าแล้ว", "success")
    return redirect(url_for("admin_dashboard"))

@app.post("/admin/product/delete/<int:product_id>")
@admin_required
def delete_product(product_id):
    get_db().execute("DELETE FROM products WHERE id = ?", (product_id,))
    get_db().commit()
    flash("ลบสินค้าแล้ว", "success")
    return redirect(url_for("admin_dashboard"))

@app.route("/admin/orders")
@admin_required
def admin_orders():
    orders = get_db().execute("SELECT * FROM orders ORDER BY id DESC").fetchall()
    return render_template("orders.html", orders=orders)

@app.post("/admin/order/status/<int:order_id>")
@admin_required
def update_order_status(order_id):
    status = request.form.get("status", "รอจัดส่ง")
    allowed = ["รอจัดส่ง", "กำลังจัดส่ง", "จัดส่งสำเร็จ", "ยกเลิก"]
    if status in allowed:
        get_db().execute("UPDATE orders SET status=? WHERE id=?", (status, order_id))
        get_db().commit()
    return redirect(url_for("admin_orders"))

with app.app_context():
    init_db()

if __name__ == "__main__":
    app.run(debug=True)
