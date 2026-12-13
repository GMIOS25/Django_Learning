"""
Kiểm thử E2E thực tế trên HTTP giữa cả 5 dịch vụ SOA (Bài Thực Hành Số 6).
Mặc định (--spawn): sao chép tạm 4 file SQLite vào thư mục tạm (không làm thay đổi dữ liệu thật),
khởi chạy cả 5 Django server trên các cổng riêng 18000-18004, kiểm thử toàn bộ luồng API trực tiếp
lẫn luồng điều phối qua Workflow Service (18004), rồi dọn dẹp tiến trình và thư mục tạm.
"""
import argparse
import base64
import os
import shutil
import subprocess
import sys
import tempfile
import time
from decimal import Decimal
from pathlib import Path

import requests

if hasattr(sys.stdout, 'reconfigure'):
    try:
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass

ROOT_DIR = Path(__file__).resolve().parent


def wait_for_service(url, acceptable_codes=(200,), timeout_sec=25):
    deadline = time.time() + timeout_sec
    last_err = None
    while time.time() < deadline:
        try:
            resp = requests.get(url, timeout=1.5)
            if resp.status_code in acceptable_codes:
                return True
            last_err = f"HTTP {resp.status_code}"
        except requests.RequestException as exc:
            last_err = str(exc)
        time.sleep(0.3)
    raise RuntimeError(f"Service at {url} did not become ready within {timeout_sec}s (last error: {last_err})")


def run_e2e_suite(ports):
    auth_url = f"http://127.0.0.1:{ports['auth']}"
    prod_url = f"http://127.0.0.1:{ports['product']}"
    order_url = f"http://127.0.0.1:{ports['order']}"
    report_url = f"http://127.0.0.1:{ports['report']}"
    wf_url = f"http://127.0.0.1:{ports['workflow']}"

    print("[1/4] Kiem thu Auth Service & dang nhap Base64...")
    b64_pass = base64.b64encode(b"123456").decode("utf-8")
    r_login = requests.post(f"{auth_url}/login", json={"userName": "testuser", "password": b64_pass}, timeout=5)
    assert r_login.status_code == 200, f"Login failed: {r_login.status_code} {r_login.text}"
    token = r_login.json()["token"]
    headers = {"Authorization": f"Bearer {token}"}

    r_auth = requests.post(f"{auth_url}/auth", json={"token": token}, headers=headers, timeout=5)
    assert r_auth.status_code == 200 and r_auth.json().get("valid") is True, "Auth verify failed"
    print("  -> OK (Auth login & token check passed)")

    # ------------------------------------------------------------------
    # B. Kiem thu truc tiep chuoi API Bai Thuc Hanh So 6 (Ports 8001/8002/8003)
    # ------------------------------------------------------------------
    print("[2/4] Kiem thu truc tiep chuoi API Bai Thuc Hanh So 6 (Product -> Order -> Report)...")
    r_prods = requests.get(f"{prod_url}/products", headers=headers, timeout=5)
    assert r_prods.status_code == 200, f"GET /products failed: {r_prods.text}"
    products = r_prods.json()["data"]
    assert len(products) >= 2, "Can co it nhat 2 san pham mau"
    p1 = next(p for p in products if int(p["quantity"]) >= 3)
    p1_id = p1["id"]
    p1_old_qty = int(p1["quantity"])
    p1_price = Decimal(str(p1["price"]))

    # Buoc 2: POST /orders -> POST /order_items (skip_stock_deduction=True) -> PUT /products/:id
    r_ord = requests.post(
        f"{order_url}/orders",
        json={"customer_name": "E2E Direct Customer", "customer_email": "direct@e2e.local", "status": "pending"},
        headers=headers,
        timeout=5,
    )
    assert r_ord.status_code == 201, f"POST /orders failed: {r_ord.text}"
    direct_order_id = r_ord.json()["data"]["id"]

    r_item = requests.post(
        f"{order_url}/order_items",
        json={
            "order_id": direct_order_id,
            "product_id": p1_id,
            "quantity": 1,
            "unit_price": f"{p1_price:.2f}",
            "skip_stock_deduction": True,
        },
        headers=headers,
        timeout=5,
    )
    assert r_item.status_code == 201, f"POST /order_items failed: {r_item.text}"

    # Xac minh ton kho CHUA bi tru kep truoc khi goi PUT /products/:id
    r_p1_mid = requests.get(f"{prod_url}/products/{p1_id}", headers=headers, timeout=5)
    assert int(r_p1_mid.json()["data"]["quantity"]) == p1_old_qty, "Phat hien tru ton kho som ngoai y muon!"

    r_put_prod = requests.put(
        f"{prod_url}/products/{p1_id}",
        json={"quantity": p1_old_qty - 1},
        headers=headers,
        timeout=5,
    )
    assert r_put_prod.status_code == 200, f"PUT /products/{p1_id} failed: {r_put_prod.text}"
    assert int(r_put_prod.json()["data"]["quantity"]) == p1_old_qty - 1

    # Buoc 3: PUT /orders/:id -> completed
    r_ord_done = requests.put(
        f"{order_url}/orders/{direct_order_id}",
        json={"status": "completed"},
        headers=headers,
        timeout=5,
    )
    assert r_ord_done.status_code == 200 and r_ord_done.json()["data"]["status"] == "completed"

    # Buoc 4: POST /reports/orders (auto_create_product_reports=False) -> POST /reports/products
    direct_cost = (p1_price * Decimal("0.70")).quantize(Decimal("0.01"))
    r_ord_rep = requests.post(
        f"{report_url}/reports/orders",
        json={"order_id": direct_order_id, "total_cost": f"{direct_cost:.2f}", "auto_create_product_reports": False},
        headers=headers,
        timeout=5,
    )
    assert r_ord_rep.status_code == 201, f"POST /reports/orders failed: {r_ord_rep.text}"
    direct_rep_id = r_ord_rep.json()["data"]["id"]
    assert len(r_ord_rep.json()["data"]["product_reports"]) == 0, "Khong duoc tao san pham con khi tat auto!"

    r_prod_rep = requests.post(
        f"{report_url}/reports/products",
        json={
            "order_report_id": direct_rep_id,
            "product_id": p1_id,
            "total_sold": 1,
            "revenue": f"{p1_price:.2f}",
            "cost": f"{direct_cost:.2f}",
        },
        headers=headers,
        timeout=5,
    )
    assert r_prod_rep.status_code == 201, f"POST /reports/products failed: {r_prod_rep.text}"
    direct_pr_id = r_prod_rep.json()["data"]["id"]

    # Buoc 5: Kiem tra ca 4 API thong ke
    assert requests.get(f"{report_url}/reports/orders", headers=headers, timeout=5).status_code == 200
    r_rep_det = requests.get(f"{report_url}/reports/orders/{direct_rep_id}", headers=headers, timeout=5)
    assert r_rep_det.status_code == 200 and len(r_rep_det.json()["data"]["product_reports"]) == 1
    assert requests.get(f"{report_url}/reports/products", headers=headers, timeout=5).status_code == 200
    r_pr_det = requests.get(f"{report_url}/reports/products/{direct_pr_id}", headers=headers, timeout=5)
    assert r_pr_det.status_code == 200
    expected_profit = p1_price - direct_cost
    assert Decimal(r_pr_det.json()["data"]["profit"]) == expected_profit
    print(f"  -> OK (Direct Lab 6 sequence passed: Order #{direct_order_id}, Report #{direct_rep_id}, Profit {expected_profit})")

    # ------------------------------------------------------------------
    # C. Kiem thu Workflow Service & Web Client UI (Port 8004)
    # ------------------------------------------------------------------
    print("[3/4] Kiem thu Workflow Orchestrator Service & Web Client UI...")
    r_ui = requests.get(f"{wf_url}/", timeout=5)
    assert r_ui.status_code == 200 and "SOA Sales Hub" in r_ui.text
    assert requests.get(f"{wf_url}/swagger/", timeout=5).status_code == 200
    assert requests.get(f"{wf_url}/service-info/", timeout=5).status_code == 200

    r_health = requests.get(f"{wf_url}/workflow/health", timeout=5)
    assert r_health.status_code == 200 and r_health.json()["all_online"] is True

    r_wf_login = requests.post(
        f"{wf_url}/workflow/login",
        json={"userName": "testuser", "password": "123456", "encode_mode": "base64"},
        timeout=5,
    )
    assert r_wf_login.status_code == 200 and r_wf_login.json().get("token_verified") is True
    wf_headers = {"Authorization": f"Bearer {r_wf_login.json()['token']}"}

    r_wf_prods = requests.get(f"{wf_url}/workflow/products", headers=wf_headers, timeout=5)
    assert r_wf_prods.status_code == 200 and len(r_wf_prods.json()["data"]) >= 2

    # Chon san pham thu 2 co ton kho >= 3 de dat 2 san pham
    p2 = next(p for p in r_wf_prods.json()["data"] if p["id"] != p1_id and int(p["quantity"]) >= 3)
    p2_id = p2["id"]
    p2_old_qty = int(p2["quantity"])

    # Thu dat qua ton kho -> phai bi chan 400
    r_bad_checkout = requests.post(
        f"{wf_url}/workflow/orders/checkout",
        json={
            "customer_name": "Bad Order",
            "customer_email": "bad@e2e.local",
            "items": [{"product_id": p2_id, "quantity": 9999}],
        },
        headers=wf_headers,
        timeout=5,
    )
    assert r_bad_checkout.status_code == 400

    # Dat hop le 2 san pham
    r_checkout = requests.post(
        f"{wf_url}/workflow/orders/checkout",
        json={
            "customer_name": "Tran Thi Hoa",
            "customer_email": "hoa.tran@e2e.local",
            "items": [{"product_id": p2_id, "quantity": 2}],
        },
        headers=wf_headers,
        timeout=5,
    )
    assert r_checkout.status_code == 201, f"Workflow checkout failed: {r_checkout.text}"
    wf_order_id = r_checkout.json()["order"]["id"]
    assert r_checkout.json()["stock_updates"][0]["new_quantity"] == p2_old_qty - 2

    # Kiem tra ton kho thuc te tren Product Service khop chinh xac p2_old_qty - 2 (khong tru kep)
    r_p2_check = requests.get(f"{prod_url}/products/{p2_id}", headers=wf_headers, timeout=5)
    assert int(r_p2_check.json()["data"]["quantity"]) == p2_old_qty - 2

    # Buoc 3 qua Workflow
    r_status = requests.put(
        f"{wf_url}/workflow/orders/{wf_order_id}/status",
        json={"status": "completed", "payment_method": "VNPay", "shipping_provider": "GHN"},
        headers=wf_headers,
        timeout=5,
    )
    assert r_status.status_code == 200 and r_status.json()["order"]["status"] == "completed"

    # Buoc 4 qua Workflow
    r_wf_rep = requests.post(
        f"{wf_url}/workflow/orders/{wf_order_id}/reports",
        json={"default_cost_ratio": "0.70"},
        headers=wf_headers,
        timeout=5,
    )
    assert r_wf_rep.status_code == 201, f"Workflow reports failed: {r_wf_rep.text}"
    wf_rep_id = r_wf_rep.json()["order_report"]["id"]
    wf_pr_id = r_wf_rep.json()["product_reports"][0]["id"]

    # Kiem tra chong tao trung -> 409
    r_dup_rep = requests.post(
        f"{wf_url}/workflow/orders/{wf_order_id}/reports",
        json={"default_cost_ratio": "0.70"},
        headers=wf_headers,
        timeout=5,
    )
    assert r_dup_rep.status_code == 409

    # Buoc 5 qua Workflow
    r_stats = requests.get(f"{wf_url}/workflow/statistics", headers=wf_headers, timeout=5)
    assert r_stats.status_code == 200 and Decimal(r_stats.json()["kpi"]["total_profit"]) > 0
    assert requests.get(f"{wf_url}/workflow/statistics/orders/{wf_rep_id}", headers=wf_headers, timeout=5).status_code == 200
    assert requests.get(f"{wf_url}/workflow/statistics/products/{wf_pr_id}", headers=wf_headers, timeout=5).status_code == 200
    print(f"  -> OK (Workflow steps 1-5 passed: Order #{wf_order_id}, Report #{wf_rep_id})")

    # ------------------------------------------------------------------
    # D. Kiem thu Endpoint chay tron quy trinh /workflow/full-purchase
    # ------------------------------------------------------------------
    print("[4/4] Kiem thu Endpoint tu dong hoa tron quy trinh /workflow/full-purchase...")
    r_full = requests.post(
        f"{wf_url}/workflow/full-purchase",
        json={
            "customer_name": "Le Minh Tuan",
            "customer_email": "tuan.le@e2e.local",
            "items": [{"product_id": p2_id, "quantity": 1}],
            "auto_complete": True,
            "auto_report": True,
        },
        headers=wf_headers,
        timeout=10,
    )
    assert r_full.status_code == 201, f"Full purchase failed: {r_full.text}"
    full_data = r_full.json()
    assert full_data["order"]["status"] == "completed"
    assert full_data["stock_updates"][0]["new_quantity"] == p2_old_qty - 3
    assert len(full_data["api_trace"]) >= 10
    print(f"  -> OK (Full purchase Order #{full_data['order']['id']} traced {len(full_data['api_trace'])} SOA HTTP calls)")


def run_with_spawned_servers():
    ports = {
        "auth": 18000,
        "product": 18001,
        "order": 18002,
        "report": 18003,
        "workflow": 18004,
    }
    procs = []
    with tempfile.TemporaryDirectory(prefix="soa_lab6_e2e_") as tmpdir:
        tmp = Path(tmpdir)
        auth_db = tmp / "db.sqlite3"
        prod_db = tmp / "products_db.sqlite3"
        order_db = tmp / "orders_db.sqlite3"
        report_db = tmp / "reports_db.sqlite3"
        wf_db = tmp / "workflow_db.sqlite3"

        shutil.copy2(ROOT_DIR / "db.sqlite3", auth_db)
        shutil.copy2(ROOT_DIR / "product_service" / "products_db.sqlite3", prod_db)
        shutil.copy2(ROOT_DIR / "order_service" / "orders_db.sqlite3", order_db)
        shutil.copy2(ROOT_DIR / "report_service" / "reports_db.sqlite3", report_db)

        base_env = os.environ.copy()
        specs = [
            ("Auth", ROOT_DIR / "manage.py", ports["auth"], {
                "AUTH_DB_PATH": str(auth_db),
            }, f"http://127.0.0.1:{ports['auth']}/auth", (200, 400)),
            ("Product", ROOT_DIR / "product_service" / "manage.py", ports["product"], {
                "PRODUCT_DB_PATH": str(prod_db),
                "AUTH_SERVICE_URL": f"http://127.0.0.1:{ports['auth']}/auth",
            }, f"http://127.0.0.1:{ports['product']}/", (200,)),
            ("Order", ROOT_DIR / "order_service" / "manage.py", ports["order"], {
                "ORDER_DB_PATH": str(order_db),
                "AUTH_SERVICE_URL": f"http://127.0.0.1:{ports['auth']}/auth",
                "PRODUCT_SERVICE_URL": f"http://127.0.0.1:{ports['product']}/products",
            }, f"http://127.0.0.1:{ports['order']}/", (200,)),
            ("Report", ROOT_DIR / "report_service" / "manage.py", ports["report"], {
                "REPORT_DB_PATH": str(report_db),
                "AUTH_SERVICE_URL": f"http://127.0.0.1:{ports['auth']}/auth",
                "PRODUCT_SERVICE_URL": f"http://127.0.0.1:{ports['product']}/products",
                "ORDER_SERVICE_URL": f"http://127.0.0.1:{ports['order']}/orders",
            }, f"http://127.0.0.1:{ports['report']}/", (200,)),
            ("Workflow", ROOT_DIR / "workflow_service" / "manage.py", ports["workflow"], {
                "WORKFLOW_DB_PATH": str(wf_db),
                "AUTH_SERVICE_BASE_URL": f"http://127.0.0.1:{ports['auth']}",
                "PRODUCT_SERVICE_BASE_URL": f"http://127.0.0.1:{ports['product']}",
                "ORDER_SERVICE_BASE_URL": f"http://127.0.0.1:{ports['order']}",
                "REPORT_SERVICE_BASE_URL": f"http://127.0.0.1:{ports['report']}",
            }, f"http://127.0.0.1:{ports['workflow']}/service-info/", (200,)),
        ]

        try:
            print("Dang khoi dong 5 dich vu SOA tren cac cong co lap (18000-18004)...")
            for name, manage_py, port, extra_env, health_url, ok_codes in specs:
                env = base_env.copy()
                env.update(extra_env)
                proc = subprocess.Popen(
                    [sys.executable, str(manage_py), "runserver", f"127.0.0.1:{port}", "--noreload"],
                    cwd=str(ROOT_DIR),
                    env=env,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                procs.append((name, proc))

            for name, _, port, _, health_url, ok_codes in specs:
                wait_for_service(health_url, acceptable_codes=ok_codes, timeout_sec=25)
                print(f"  - {name} Service san sang tai {health_url}")

            run_e2e_suite(ports)
            print("\n[THANH CONG] TOAN BO KIEM THU E2E 5 DICH VU SOA DA DAT 100%!")
        finally:
            print("Dang tat 5 tien trinh kiem thu E2E...")
            for _, proc in procs:
                if proc.poll() is None:
                    proc.terminate()
            for _, proc in procs:
                if proc.poll() is None:
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait(timeout=3)


def main():
    parser = argparse.ArgumentParser(description="E2E test runner cho Bai Thuc Hanh So 6 (5 SOA services).")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--spawn", action="store_true", help="Tu dong bat 5 server tren cong co lap 18000-18004 (mac dinh)")
    mode.add_argument("--live", action="store_true", help="Chay kiem thu truc tiep tren cac cong dang chay 8000-8004")
    args = parser.parse_args()

    if args.live:
        ports = {"auth": 8000, "product": 8001, "order": 8002, "report": 8003, "workflow": 8004}
        run_e2e_suite(ports)
    else:
        run_with_spawned_servers()


if __name__ == "__main__":
    main()
