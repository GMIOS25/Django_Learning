import base64
import hashlib
from decimal import Decimal
from unittest.mock import patch, MagicMock
from django.test import TestCase
from rest_framework import status
from rest_framework.test import APIClient


def _mock_response(status_code=200, json_data=None):
    resp = MagicMock()
    resp.status_code = status_code
    resp.json.return_value = json_data if json_data is not None else {}
    resp.text = str(json_data or '')
    return resp


class WorkflowServiceTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.auth_headers = {'HTTP_AUTHORIZATION': 'Bearer fake.jwt.token'}

    # ==================================================================
    # 1. WEB CLIENT, SCHEMA, SWAGGER & HEALTH
    # ==================================================================

    def test_web_client_ui_renders(self):
        """Giao diện Web Client tại / trả về HTTP 200 kèm các phần tử chính."""
        resp = self.client.get('/')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        content = resp.content.decode('utf-8')
        self.assertIn('SOA Sales Hub', content)
        self.assertIn('loginForm', content)
        self.assertIn('checkoutForm', content)

    def test_service_info_schema_and_swagger(self):
        """Endpoint service-info, OpenAPI schema và Swagger UI hoạt động bình thường."""
        self.assertEqual(self.client.get('/service-info/').status_code, status.HTTP_200_OK)
        self.assertEqual(self.client.get('/api/schema/').status_code, status.HTTP_200_OK)
        self.assertEqual(self.client.get('/swagger/').status_code, status.HTTP_200_OK)

    @patch('sales.service_clients.requests.request')
    def test_health_check_reports_all_services(self, mock_req):
        """Kiểm tra health check 4 dịch vụ SOA."""
        mock_req.side_effect = [
            _mock_response(400, {'valid': False}),  # Auth /auth without token returns 400
            _mock_response(200, {'status': 'running'}),
            _mock_response(200, {'status': 'running'}),
            _mock_response(200, {'status': 'running'}),
        ]
        resp = self.client.get('/workflow/health')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        data = resp.json()
        self.assertTrue(data['all_online'])
        self.assertTrue(data['services']['auth']['online'])
        self.assertTrue(data['services']['report']['online'])

    @patch('sales.service_clients.requests.request')
    def test_health_check_handles_offline_service(self, mock_req):
        """Khi một dịch vụ ngoại tuyến, health check báo degraded nhưng không crash."""
        import requests
        mock_req.side_effect = [
            _mock_response(400, {}),
            requests.RequestException("Connection refused"),
            _mock_response(200, {}),
            _mock_response(200, {}),
        ]
        resp = self.client.get('/workflow/health')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        data = resp.json()
        self.assertFalse(data['all_online'])
        self.assertEqual(data['status'], 'degraded')
        self.assertFalse(data['services']['product']['online'])

    # ==================================================================
    # 2. AUTHENTICATION & LOGIN
    # ==================================================================

    def test_protected_endpoints_require_bearer_token(self):
        """Thiếu Bearer token trả về 401 Unauthorized."""
        self.assertEqual(self.client.get('/workflow/products').status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(self.client.get('/workflow/orders').status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(self.client.get('/workflow/statistics').status_code, status.HTTP_401_UNAUTHORIZED)

    @patch('sales.service_clients.requests.request')
    def test_workflow_login_base64_success(self, mock_req):
        """Đăng nhập encode Base64 thành công và xác thực token."""
        mock_req.side_effect = [
            _mock_response(200, {'token': 'jwt.abc.123', 'user': {'IdUser': 1, 'UserName': 'testuser'}}),
            _mock_response(200, {'valid': True}),
        ]
        resp = self.client.post(
            '/workflow/login',
            {'userName': 'testuser', 'password': '123456', 'encode_mode': 'base64'},
            format='json',
        )
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        data = resp.json()
        self.assertEqual(data['token'], 'jwt.abc.123')
        self.assertTrue(data['token_verified'])
        # Đảm bảo password gửi sang Auth Service là Base64 của '123456'
        sent_json = mock_req.call_args_list[0].kwargs['json']
        self.assertEqual(sent_json['password'], base64.b64encode(b'123456').decode('utf-8'))

    @patch('sales.service_clients.requests.request')
    def test_workflow_login_md5_wrong_password_returns_401(self, mock_req):
        """Sai mật khẩu truyền tiếp lỗi 401 từ Auth Service."""
        mock_req.return_value = _mock_response(401, {'detail': 'Mật khẩu không chính xác.'})
        resp = self.client.post(
            '/workflow/login',
            {'userName': 'testuser', 'password': 'wrong', 'encode_mode': 'md5'},
            format='json',
        )
        self.assertEqual(resp.status_code, status.HTTP_401_UNAUTHORIZED)
        sent_json = mock_req.call_args_list[0].kwargs['json']
        self.assertEqual(sent_json['password'], hashlib.md5(b'wrong').hexdigest())

    # ==================================================================
    # 3. STEP 1: PRODUCTS
    # ==================================================================

    @patch('sales.service_clients.requests.request')
    def test_get_workflow_products_enriches_stock_status(self, mock_req):
        """Bước 1: Lấy sản phẩm từ Product Service và gắn trạng thái tồn kho."""
        mock_req.return_value = _mock_response(200, {
            'total': 3,
            'data': [
                {'id': 1, 'name': 'Laptop', 'price': '20000000.00', 'quantity': 10},
                {'id': 2, 'name': 'Mouse', 'price': '500000.00', 'quantity': 3},
                {'id': 3, 'name': 'Desk', 'price': '1000000.00', 'quantity': 0},
            ]
        })
        resp = self.client.get('/workflow/products?search=a', **self.auth_headers)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        items = resp.json()['data']
        self.assertEqual(items[0]['stock_status'], 'in_stock')
        self.assertEqual(items[1]['stock_status'], 'low_stock')
        self.assertEqual(items[2]['stock_status'], 'out_of_stock')
        self.assertEqual(len(resp.json()['api_trace']), 1)

    # ==================================================================
    # 4. STEP 2: CHECKOUT (ORDERS + ORDER_ITEMS + PUT PRODUCTS)
    # ==================================================================

    @patch('sales.service_clients.requests.request')
    def test_checkout_orchestrates_exact_lab6_sequence(self, mock_req):
        """Bước 2: Gọi đúng chuỗi GET /products/:id -> POST /orders -> POST /order_items -> PUT /products/:id."""
        mock_req.side_effect = [
            _mock_response(200, {'data': {'id': 1, 'name': 'Laptop', 'description': 'Desc', 'price': '20000000.00', 'quantity': 10}}),
            _mock_response(201, {'data': {'id': 50, 'customer_name': 'An', 'customer_email': 'an@test.com', 'status': 'pending'}}),
            _mock_response(201, {'data': {'id': 100, 'order_id': 50, 'product_id': 1, 'quantity': 2}}),
            _mock_response(200, {'data': {'id': 1, 'name': 'Laptop', 'price': '20000000.00', 'quantity': 8}}),
            _mock_response(200, {'data': {'id': 50, 'customer_name': 'An', 'total_amount': '40000000.00', 'status': 'pending', 'items': [{'product_id': 1, 'quantity': 2}]}}),
        ]

        payload = {
            'customer_name': 'An',
            'customer_email': 'an@test.com',
            'items': [{'product_id': 1, 'quantity': 2}],
        }
        resp = self.client.post('/workflow/orders/checkout', payload, format='json', **self.auth_headers)
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        data = resp.json()
        self.assertEqual(data['order']['id'], 50)
        self.assertEqual(data['stock_updates'][0]['old_quantity'], 10)
        self.assertEqual(data['stock_updates'][0]['new_quantity'], 8)

        # Kiểm tra đúng thứ tự và tham số gọi liên dịch vụ
        calls = mock_req.call_args_list
        self.assertEqual(calls[0].kwargs['method'], 'GET')
        self.assertTrue(calls[0].kwargs['url'].endswith('/products/1'))
        self.assertEqual(calls[1].kwargs['method'], 'POST')
        self.assertTrue(calls[1].kwargs['url'].endswith('/orders'))
        self.assertEqual(calls[2].kwargs['method'], 'POST')
        self.assertTrue(calls[2].kwargs['url'].endswith('/order_items'))
        self.assertTrue(calls[2].kwargs['json']['skip_stock_deduction'])
        self.assertEqual(calls[3].kwargs['method'], 'PUT')
        self.assertTrue(calls[3].kwargs['url'].endswith('/products/1'))
        self.assertEqual(calls[3].kwargs['json']['quantity'], 8)

    @patch('sales.service_clients.requests.request')
    def test_checkout_insufficient_stock_stops_before_creating_order(self, mock_req):
        """Khi không đủ tồn kho, dừng ngay với HTTP 400 và không gọi POST /orders."""
        mock_req.return_value = _mock_response(200, {'data': {'id': 1, 'name': 'Laptop', 'price': '20000000.00', 'quantity': 1}})
        payload = {
            'customer_name': 'An',
            'customer_email': 'an@test.com',
            'items': [{'product_id': 1, 'quantity': 5}],
        }
        resp = self.client.post('/workflow/orders/checkout', payload, format='json', **self.auth_headers)
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(mock_req.call_count, 1)

    @patch('sales.service_clients.requests.request')
    def test_checkout_rollback_when_order_item_fails(self, mock_req):
        """Nếu POST /order_items lỗi, tự động gọi DELETE /orders/<id> để rollback."""
        mock_req.side_effect = [
            _mock_response(200, {'data': {'id': 1, 'name': 'Laptop', 'price': '20000000.00', 'quantity': 10}}),
            _mock_response(201, {'data': {'id': 55}}),
            _mock_response(400, {'detail': 'Lỗi thêm mặt hàng'}),
            _mock_response(200, {'message': 'Deleted'}),
        ]
        payload = {
            'customer_name': 'An',
            'customer_email': 'an@test.com',
            'items': [{'product_id': 1, 'quantity': 2}],
        }
        resp = self.client.post('/workflow/orders/checkout', payload, format='json', **self.auth_headers)
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        last_call = mock_req.call_args_list[-1]
        self.assertEqual(last_call.kwargs['method'], 'DELETE')
        self.assertTrue(last_call.kwargs['url'].endswith('/orders/55'))

    @patch('sales.service_clients.requests.request')
    def test_checkout_rollback_when_put_product_fails(self, mock_req):
        """Nếu PUT /products/<id> lỗi giữa chừng, hoàn kho sản phẩm trước và xóa đơn hàng."""
        mock_req.side_effect = [
            _mock_response(200, {'data': {'id': 1, 'name': 'P1', 'description': '', 'price': '100.00', 'quantity': 10}}),
            _mock_response(200, {'data': {'id': 2, 'name': 'P2', 'description': '', 'price': '200.00', 'quantity': 5}}),
            _mock_response(201, {'data': {'id': 77}}),
            _mock_response(201, {'data': {'id': 1}}),
            _mock_response(201, {'data': {'id': 2}}),
            _mock_response(200, {'data': {'id': 1, 'quantity': 9}}),
            _mock_response(500, {'detail': 'Product Service DB error'}),
            _mock_response(200, {'data': {'id': 1, 'quantity': 10}}),  # Restore P1
            _mock_response(200, {'message': 'Deleted'}),  # Delete order 77
        ]
        payload = {
            'customer_name': 'An',
            'customer_email': 'an@test.com',
            'items': [
                {'product_id': 1, 'quantity': 1},
                {'product_id': 2, 'quantity': 1},
            ],
        }
        resp = self.client.post('/workflow/orders/checkout', payload, format='json', **self.auth_headers)
        self.assertEqual(resp.status_code, status.HTTP_502_BAD_GATEWAY)
        calls = mock_req.call_args_list
        self.assertEqual(calls[-2].kwargs['method'], 'PUT')
        self.assertEqual(calls[-2].kwargs['json']['quantity'], 10)
        self.assertEqual(calls[-1].kwargs['method'], 'DELETE')
        self.assertTrue(calls[-1].kwargs['url'].endswith('/orders/77'))

    # ==================================================================
    # 5. STEP 3: UPDATE ORDER STATUS
    # ==================================================================

    @patch('sales.service_clients.requests.request')
    def test_update_order_status_completed(self, mock_req):
        """Bước 3: Cập nhật trạng thái đơn hàng sang completed."""
        mock_req.side_effect = [
            _mock_response(200, {'data': {'id': 10, 'status': 'pending'}}),
            _mock_response(200, {'data': {'id': 10, 'status': 'completed'}}),
        ]
        resp = self.client.put(
            '/workflow/orders/10/status',
            {'status': 'completed', 'payment_method': 'VNPay', 'shipping_provider': 'GHN'},
            format='json',
            **self.auth_headers,
        )
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.json()['order']['status'], 'completed')
        self.assertEqual(resp.json()['third_party_simulation']['payment_status'], 'paid')

    @patch('sales.service_clients.requests.request')
    def test_cannot_complete_cancelled_order(self, mock_req):
        """Đơn hàng đã hủy không thể chuyển sang completed."""
        mock_req.return_value = _mock_response(200, {'data': {'id': 10, 'status': 'cancelled'}})
        resp = self.client.put(
            '/workflow/orders/10/status',
            {'status': 'completed'},
            format='json',
            **self.auth_headers,
        )
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    # ==================================================================
    # 6. STEP 4: CREATE REPORTS
    # ==================================================================

    @patch('sales.service_clients.requests.request')
    def test_create_reports_success_and_calls_both_endpoints(self, mock_req):
        """Bước 4: Tạo báo cáo đơn hàng + từng báo cáo sản phẩm chính xác."""
        order_data = {
            'id': 10,
            'status': 'completed',
            'total_amount': '10000000.00',
            'items': [
                {'product_id': 1, 'quantity': 2, 'total_price': '6000000.00'},
                {'product_id': 2, 'quantity': 1, 'total_price': '4000000.00'},
            ],
        }
        mock_req.side_effect = [
            _mock_response(200, {'data': order_data}),
            _mock_response(200, {'data': []}),  # no existing report
            _mock_response(201, {'data': {'id': 21, 'order_id': 10, 'total_revenue': '10000000.00', 'total_cost': '7000000.00', 'total_profit': '3000000.00'}}),
            _mock_response(201, {'data': {'id': 31, 'order_report_id': 21, 'product_id': 1, 'total_sold': 2, 'revenue': '6000000.00', 'cost': '4200000.00', 'profit': '1800000.00'}}),
            _mock_response(201, {'data': {'id': 32, 'order_report_id': 21, 'product_id': 2, 'total_sold': 1, 'revenue': '4000000.00', 'cost': '2800000.00', 'profit': '1200000.00'}}),
            _mock_response(200, {'data': {'id': 21, 'order_id': 10, 'total_revenue': '10000000.00', 'total_cost': '7000000.00', 'total_profit': '3000000.00', 'product_reports': [{'id': 31}, {'id': 32}]}}),
        ]

        resp = self.client.post(
            '/workflow/orders/10/reports',
            {'default_cost_ratio': '0.70'},
            format='json',
            **self.auth_headers,
        )
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        data = resp.json()
        self.assertEqual(Decimal(data['summary']['total_profit']), Decimal('3000000.00'))
        self.assertEqual(len(data['product_reports']), 2)
        # Xác nhận POST /reports/orders có auto_create_product_reports=False
        ord_rep_call = mock_req.call_args_list[2]
        self.assertFalse(ord_rep_call.kwargs['json']['auto_create_product_reports'])

    @patch('sales.service_clients.requests.request')
    def test_create_reports_rejects_duplicate_by_default(self, mock_req):
        """Không cho tạo trùng báo cáo cho cùng order_id trừ khi allow_duplicate=True."""
        mock_req.side_effect = [
            _mock_response(200, {'data': {'id': 10, 'status': 'completed', 'items': [{'product_id': 1, 'quantity': 1, 'total_price': '1000.00'}]}}),
            _mock_response(200, {'data': [{'id': 99, 'order_id': 10}]}),
        ]
        resp = self.client.post('/workflow/orders/10/reports', {}, format='json', **self.auth_headers)
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)

    @patch('sales.service_clients.requests.request')
    def test_create_reports_rollback_on_product_report_error(self, mock_req):
        """Nếu POST /reports/products lỗi, xóa báo cáo đơn hàng vừa tạo."""
        mock_req.side_effect = [
            _mock_response(200, {'data': {'id': 10, 'status': 'completed', 'items': [{'product_id': 1, 'quantity': 1, 'total_price': '1000.00'}]}}),
            _mock_response(200, {'data': []}),
            _mock_response(201, {'data': {'id': 88}}),
            _mock_response(400, {'detail': 'Bad product report'}),
            _mock_response(200, {'message': 'Deleted'}),
        ]
        resp = self.client.post('/workflow/orders/10/reports', {}, format='json', **self.auth_headers)
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        last_call = mock_req.call_args_list[-1]
        self.assertEqual(last_call.kwargs['method'], 'DELETE')
        self.assertTrue(last_call.kwargs['url'].endswith('/reports/orders/88'))

    # ==================================================================
    # 7. STEP 5: STATISTICS & DETAILS & FULL PURCHASE
    # ==================================================================

    @patch('sales.service_clients.requests.request')
    def test_statistics_aggregates_kpi_and_product_summary(self, mock_req):
        """Bước 5: Tổng hợp KPI và bảng xếp hạng sản phẩm chính xác."""
        mock_req.side_effect = [
            _mock_response(200, {'data': [{'id': 1, 'order_id': 10, 'total_revenue': '3000.00', 'total_cost': '2000.00', 'total_profit': '1000.00', 'product_reports': [{'id': 1}, {'id': 2}]}]}),
            _mock_response(200, {'data': [
                {'id': 1, 'order_report_id': 1, 'product_id': 1, 'total_sold': 2, 'revenue': '2000.00', 'cost': '1300.00', 'profit': '700.00'},
                {'id': 2, 'order_report_id': 1, 'product_id': 2, 'total_sold': 1, 'revenue': '1000.00', 'cost': '700.00', 'profit': '300.00'},
            ]}),
            _mock_response(200, {'data': [{'id': 1, 'name': 'Laptop', 'quantity': 8}, {'id': 2, 'name': 'Mouse', 'quantity': 20}]}),
            _mock_response(200, {'data': [{'id': 10, 'customer_name': 'An', 'customer_email': 'an@test.com', 'status': 'completed'}]}),
        ]
        resp = self.client.get('/workflow/statistics', **self.auth_headers)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        data = resp.json()
        self.assertEqual(Decimal(data['kpi']['total_revenue']), Decimal('3000.00'))
        self.assertEqual(Decimal(data['kpi']['total_profit']), Decimal('1000.00'))
        self.assertEqual(data['kpi']['total_units_sold'], 3)
        self.assertEqual(data['product_summary'][0]['product_name'], 'Laptop')

    @patch('sales.service_clients.requests.request')
    def test_statistics_detail_endpoints(self, mock_req):
        """Bước 5b/5c: Chi tiết báo cáo đơn hàng và sản phẩm theo ID."""
        mock_req.side_effect = [
            _mock_response(200, {'data': {'id': 5, 'order_id': 10, 'total_revenue': '1000.00'}}),
            _mock_response(200, {'data': {'id': 10, 'customer_name': 'An'}}),
            _mock_response(200, {'data': {'id': 7, 'product_id': 1, 'total_sold': 2}}),
            _mock_response(200, {'data': {'id': 1, 'name': 'Laptop', 'quantity': 5}}),
        ]
        r_order = self.client.get('/workflow/statistics/orders/5', **self.auth_headers)
        self.assertEqual(r_order.status_code, status.HTTP_200_OK)
        self.assertEqual(r_order.json()['order_info']['customer_name'], 'An')

        r_prod = self.client.get('/workflow/statistics/products/7', **self.auth_headers)
        self.assertEqual(r_prod.status_code, status.HTTP_200_OK)
        self.assertEqual(r_prod.json()['product_info']['name'], 'Laptop')

    @patch('sales.service_clients.requests.request')
    def test_full_purchase_orchestration_e2e(self, mock_req):
        """Chạy trọn vẹn 5 bước qua /workflow/full-purchase."""
        mock_req.side_effect = [
            _mock_response(200, {'data': [{'id': 1, 'name': 'Laptop', 'price': '1000000.00', 'quantity': 5}]}),  # GET /products
            _mock_response(200, {'data': {'id': 1, 'name': 'Laptop', 'description': '', 'price': '1000000.00', 'quantity': 5}}),  # GET /products/1
            _mock_response(201, {'data': {'id': 12, 'customer_name': 'Binh', 'status': 'pending'}}),  # POST /orders
            _mock_response(201, {'data': {'id': 20, 'order_id': 12, 'product_id': 1, 'quantity': 2}}),  # POST /order_items
            _mock_response(200, {'data': {'id': 1, 'quantity': 3}}),  # PUT /products/1
            _mock_response(200, {'data': {'id': 12, 'status': 'pending', 'total_amount': '2000000.00', 'items': [{'product_id': 1, 'quantity': 2, 'total_price': '2000000.00'}]}}),  # GET /orders/12
            _mock_response(200, {'data': {'id': 12, 'status': 'completed', 'total_amount': '2000000.00', 'items': [{'product_id': 1, 'quantity': 2, 'total_price': '2000000.00'}]}}),  # PUT /orders/12
            _mock_response(200, {'data': []}),  # GET /reports/orders?order_id=12
            _mock_response(201, {'data': {'id': 30, 'order_id': 12}}),  # POST /reports/orders
            _mock_response(201, {'data': {'id': 40, 'order_report_id': 30, 'product_id': 1, 'total_sold': 2, 'revenue': '2000000.00', 'cost': '1400000.00', 'profit': '600000.00'}}),  # POST /reports/products
            _mock_response(200, {'data': {'id': 30, 'order_id': 12, 'total_revenue': '2000000.00', 'total_cost': '1400000.00', 'total_profit': '600000.00', 'product_reports': [{'id': 40}]}}),  # GET /reports/orders/30
            _mock_response(200, {'data': {'id': 40, 'product_id': 1, 'profit': '600000.00'}}),  # GET /reports/products/40
        ]
        payload = {
            'customer_name': 'Binh',
            'customer_email': 'binh@test.com',
            'items': [{'product_id': 1, 'quantity': 2}],
            'auto_complete': True,
            'auto_report': True,
        }
        resp = self.client.post('/workflow/full-purchase', payload, format='json', **self.auth_headers)
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        data = resp.json()
        self.assertEqual(data['order']['status'], 'completed')
        self.assertEqual(data['stock_updates'][0]['new_quantity'], 3)
        self.assertEqual(Decimal(data['report_summary']['total_profit']), Decimal('600000.00'))
        self.assertEqual(len(data['api_trace']), 12)
