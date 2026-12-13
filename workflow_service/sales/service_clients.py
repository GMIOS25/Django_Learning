import copy
import logging
import sys
import time
import requests
from django.conf import settings

logger = logging.getLogger(__name__)


class SOAClient:
    """
    HTTP Client điều phối giao tiếp liên dịch vụ (Inter-Service) giữa Workflow Service (cổng 8004)
    và 4 dịch vụ SOA (Auth :8000, Product :8001, Order :8002, Reporting :8003).
    Ghi nhận nhật ký (api_trace) cho từng lời gọi HTTP để hiển thị trực quan trên giao diện Client.
    """

    def __init__(self, token=None):
        self.token = token
        self.trace = []

    @classmethod
    def get_auth_base(cls):
        return getattr(settings, 'AUTH_SERVICE_BASE_URL', 'http://127.0.0.1:8000').rstrip('/')

    @classmethod
    def get_product_base(cls):
        return getattr(settings, 'PRODUCT_SERVICE_BASE_URL', 'http://127.0.0.1:8001').rstrip('/')

    @classmethod
    def get_order_base(cls):
        return getattr(settings, 'ORDER_SERVICE_BASE_URL', 'http://127.0.0.1:8002').rstrip('/')

    @classmethod
    def get_report_base(cls):
        return getattr(settings, 'REPORT_SERVICE_BASE_URL', 'http://127.0.0.1:8003').rstrip('/')

    @classmethod
    def get_timeout(cls, override=None):
        if override is not None:
            return override
        if 'test' in sys.argv:
            return 0.5
        return getattr(settings, 'SOA_REQUEST_TIMEOUT', 5)

    @staticmethod
    def _redact_payload(payload):
        if not isinstance(payload, dict):
            return payload
        safe = copy.deepcopy(payload)
        if 'password' in safe:
            safe['password'] = '***'
        return safe

    def _request(
        self,
        service_name,
        method,
        url,
        step_label,
        json_body=None,
        params=None,
        include_auth=True,
        extra_headers=None,
        timeout=None,
    ):
        headers = {}
        if include_auth and self.token:
            headers['Authorization'] = f'Bearer {self.token}'
        if extra_headers:
            headers.update(extra_headers)

        started = time.perf_counter()
        effective_timeout = self.get_timeout(timeout)

        try:
            resp = requests.request(
                method=method.upper(),
                url=url,
                json=json_body,
                params=params,
                headers=headers,
                timeout=effective_timeout,
            )
            elapsed_ms = round((time.perf_counter() - started) * 1000, 1)

            try:
                data = resp.json()
            except ValueError:
                data = {'raw': resp.text[:300]}

            ok = 200 <= resp.status_code < 300
            err_msg = None
            summary = ''
            if isinstance(data, dict):
                summary = data.get('message') or data.get('detail') or data.get('error') or ''
                if not ok:
                    err_detail = data.get('detail') or data.get('message') or data.get('error')
                    if not err_detail and isinstance(data.get('errors'), dict):
                        err_detail = str(data['errors'])
                    err_msg = err_detail or f"{service_name} phản hồi mã lỗi {resp.status_code}."
            elif not ok:
                err_msg = f"{service_name} phản hồi mã lỗi {resp.status_code}."

            self.trace.append({
                'step': step_label,
                'service': service_name,
                'method': method.upper(),
                'url': url,
                'params': params,
                'request_body': self._redact_payload(json_body),
                'status_code': resp.status_code,
                'duration_ms': elapsed_ms,
                'ok': ok,
                'summary': summary or (f"HTTP {resp.status_code}" if ok else err_msg),
                'response_body': data,
            })

            return data, resp.status_code, err_msg

        except requests.RequestException as exc:
            elapsed_ms = round((time.perf_counter() - started) * 1000, 1)
            err_msg = f"Không thể kết nối tới {service_name} ({url}): {exc}"
            logger.warning(err_msg)
            self.trace.append({
                'step': step_label,
                'service': service_name,
                'method': method.upper(),
                'url': url,
                'params': params,
                'request_body': self._redact_payload(json_body),
                'status_code': 503,
                'duration_ms': elapsed_ms,
                'ok': False,
                'summary': err_msg,
                'response_body': None,
            })
            return None, 503, err_msg

    # ------------------------------------------------------------------
    # HEALTH CHECK
    # ------------------------------------------------------------------
    def check_services_health(self):
        health_timeout = 0.5 if 'test' in sys.argv else 1.5
        targets = [
            ('auth', 'Auth Service', f"{self.get_auth_base()}/auth", {200, 400}),
            ('product', 'Product Service', f"{self.get_product_base()}/", {200}),
            ('order', 'Order Service', f"{self.get_order_base()}/", {200}),
            ('report', 'Reporting Service', f"{self.get_report_base()}/", {200}),
        ]
        results = {}
        for key, label, url, ok_codes in targets:
            started = time.perf_counter()
            online = False
            status_code = None
            error = None
            try:
                resp = requests.request(method='GET', url=url, timeout=health_timeout)
                status_code = resp.status_code
                online = status_code in ok_codes
                if not online:
                    error = f"HTTP {status_code}"
            except requests.RequestException as exc:
                error = str(exc)
            results[key] = {
                'name': label,
                'url': url,
                'online': online,
                'status_code': status_code,
                'latency_ms': round((time.perf_counter() - started) * 1000, 1),
                'error': error,
            }
        return results

    # ------------------------------------------------------------------
    # SERVICE 1: AUTH SERVICE (:8000)
    # ------------------------------------------------------------------
    def login(self, user_name, password):
        url = f"{self.get_auth_base()}/login"
        return self._request(
            service_name='Auth Service',
            method='POST',
            url=url,
            step_label='Đăng nhập lấy JWT token',
            json_body={'userName': user_name, 'password': password},
            include_auth=False,
        )

    def verify_token(self, token):
        url = f"{self.get_auth_base()}/auth"
        return self._request(
            service_name='Auth Service',
            method='POST',
            url=url,
            step_label='Xác thực lại JWT token',
            json_body={'token': token},
            include_auth=False,
            extra_headers={'Authorization': f'Bearer {token}'},
        )

    # ------------------------------------------------------------------
    # SERVICE 2: PRODUCT SERVICE (:8001)
    # ------------------------------------------------------------------
    def get_products(self, search=None):
        url = f"{self.get_product_base()}/products"
        params = {'search': search} if search else None
        return self._request(
            service_name='Product Service',
            method='GET',
            url=url,
            step_label='Bước 1: Lấy danh sách sản phẩm',
            params=params,
        )

    def get_product(self, product_id):
        url = f"{self.get_product_base()}/products/{product_id}"
        return self._request(
            service_name='Product Service',
            method='GET',
            url=url,
            step_label=f'Kiểm tra tồn kho sản phẩm #{product_id}',
        )

    def update_product(self, product_id, payload, step_label=None):
        url = f"{self.get_product_base()}/products/{product_id}"
        return self._request(
            service_name='Product Service',
            method='PUT',
            url=url,
            step_label=step_label or f'Bước 2c: Cập nhật số lượng sản phẩm #{product_id}',
            json_body=payload,
        )

    # ------------------------------------------------------------------
    # SERVICE 3: ORDER SERVICE (:8002)
    # ------------------------------------------------------------------
    def get_orders(self, status_filter=None, search=None):
        url = f"{self.get_order_base()}/orders"
        params = {}
        if status_filter:
            params['status'] = status_filter
        if search:
            params['search'] = search
        return self._request(
            service_name='Order Service',
            method='GET',
            url=url,
            step_label='Lấy danh sách đơn hàng',
            params=params or None,
        )

    def get_order(self, order_id):
        url = f"{self.get_order_base()}/orders/{order_id}"
        return self._request(
            service_name='Order Service',
            method='GET',
            url=url,
            step_label=f'Lấy chi tiết đơn hàng #{order_id}',
        )

    def create_order(self, customer_name, customer_email, status='pending'):
        url = f"{self.get_order_base()}/orders"
        return self._request(
            service_name='Order Service',
            method='POST',
            url=url,
            step_label='Bước 2a: Tạo đơn hàng mới',
            json_body={
                'customer_name': customer_name,
                'customer_email': customer_email,
                'status': status,
            },
        )

    def update_order_status(self, order_id, new_status):
        url = f"{self.get_order_base()}/orders/{order_id}"
        return self._request(
            service_name='Order Service',
            method='PUT',
            url=url,
            step_label=f'Bước 3: Cập nhật trạng thái đơn #{order_id} -> {new_status}',
            json_body={'status': new_status},
        )

    def delete_order(self, order_id):
        url = f"{self.get_order_base()}/orders/{order_id}"
        return self._request(
            service_name='Order Service',
            method='DELETE',
            url=url,
            step_label=f'Rollback: Xóa đơn hàng #{order_id}',
        )

    def create_order_item(
        self,
        order_id,
        product_id,
        quantity,
        unit_price=None,
        product_name=None,
        skip_stock_deduction=True,
    ):
        url = f"{self.get_order_base()}/order_items"
        body = {
            'order_id': order_id,
            'product_id': product_id,
            'quantity': quantity,
            'skip_stock_deduction': skip_stock_deduction,
        }
        if unit_price is not None:
            body['unit_price'] = str(unit_price)
        if product_name:
            body['product_name'] = product_name
        return self._request(
            service_name='Order Service',
            method='POST',
            url=url,
            step_label=f'Bước 2b: Thêm SP #{product_id} vào đơn #{order_id}',
            json_body=body,
        )

    # ------------------------------------------------------------------
    # SERVICE 4: REPORTING SERVICE (:8003)
    # ------------------------------------------------------------------
    def get_order_reports(self, order_id=None):
        url = f"{self.get_report_base()}/reports/orders"
        params = {'order_id': order_id} if order_id is not None else None
        return self._request(
            service_name='Reporting Service',
            method='GET',
            url=url,
            step_label='Bước 5: Lấy báo cáo theo đơn hàng',
            params=params,
        )

    def get_order_report_detail(self, report_id):
        url = f"{self.get_report_base()}/reports/orders/{report_id}"
        return self._request(
            service_name='Reporting Service',
            method='GET',
            url=url,
            step_label=f'Bước 5: Chi tiết báo cáo đơn hàng #{report_id}',
        )

    def create_order_report(self, order_id, total_cost=None, auto_create_product_reports=False):
        url = f"{self.get_report_base()}/reports/orders"
        body = {
            'order_id': order_id,
            'auto_create_product_reports': auto_create_product_reports,
        }
        if total_cost is not None:
            body['total_cost'] = str(total_cost)
        return self._request(
            service_name='Reporting Service',
            method='POST',
            url=url,
            step_label=f'Bước 4a: Tạo báo cáo đơn hàng #{order_id}',
            json_body=body,
        )

    def delete_order_report(self, report_id):
        url = f"{self.get_report_base()}/reports/orders/{report_id}"
        return self._request(
            service_name='Reporting Service',
            method='DELETE',
            url=url,
            step_label=f'Rollback: Xóa báo cáo đơn hàng #{report_id}',
        )

    def get_product_reports(self, product_id=None):
        url = f"{self.get_report_base()}/reports/products"
        params = {'product_id': product_id} if product_id is not None else None
        return self._request(
            service_name='Reporting Service',
            method='GET',
            url=url,
            step_label='Bước 5: Lấy báo cáo theo sản phẩm',
            params=params,
        )

    def get_product_report_detail(self, report_id):
        url = f"{self.get_report_base()}/reports/products/{report_id}"
        return self._request(
            service_name='Reporting Service',
            method='GET',
            url=url,
            step_label=f'Bước 5: Chi tiết báo cáo sản phẩm #{report_id}',
        )

    def create_product_report(
        self,
        product_id,
        total_sold,
        revenue,
        cost,
        order_report_id=None,
    ):
        url = f"{self.get_report_base()}/reports/products"
        body = {
            'product_id': product_id,
            'total_sold': total_sold,
            'revenue': str(revenue),
            'cost': str(cost),
        }
        if order_report_id is not None:
            body['order_report_id'] = order_report_id
        return self._request(
            service_name='Reporting Service',
            method='POST',
            url=url,
            step_label=f'Bước 4b: Tạo báo cáo sản phẩm #{product_id}',
            json_body=body,
        )
