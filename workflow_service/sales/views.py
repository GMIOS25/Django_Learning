import base64
import hashlib
from decimal import Decimal
from django.shortcuts import render
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from drf_spectacular.utils import extend_schema, OpenApiParameter, OpenApiExample, OpenApiResponse

from .serializers import (
    WorkflowLoginSerializer,
    CheckoutOrderSerializer,
    OrderStatusUpdateSerializer,
    CreateWorkflowReportSerializer,
    FullPurchaseWorkflowSerializer,
)
from .service_clients import SOAClient


def _extract_bearer_token(request):
    auth_header = request.META.get('HTTP_AUTHORIZATION', '')
    if auth_header.startswith('Bearer ') or auth_header.startswith('bearer '):
        return auth_header[7:].strip()
    if auth_header:
        return auth_header.strip()
    return None


def _require_token(request):
    token = _extract_bearer_token(request)
    if not token:
        return None, Response({
            'message': 'Chưa xác thực người dùng.',
            'detail': "Vui lòng đăng nhập và gửi Header 'Authorization: Bearer <token>'.",
        }, status=status.HTTP_401_UNAUTHORIZED)
    return token, None


def _propagate_downstream_error(status_code, err_msg, trace, default_message='Lỗi giao tiếp dịch vụ SOA.'):
    if status_code == 401:
        http_status = status.HTTP_401_UNAUTHORIZED
    elif status_code == 404:
        http_status = status.HTTP_404_NOT_FOUND
    elif status_code == 400:
        http_status = status.HTTP_400_BAD_REQUEST
    elif status_code == 409:
        http_status = status.HTTP_409_CONFLICT
    elif status_code >= 500:
        http_status = status.HTTP_503_SERVICE_UNAVAILABLE if status_code == 503 else status.HTTP_502_BAD_GATEWAY
    else:
        http_status = status.HTTP_400_BAD_REQUEST

    return Response({
        'message': default_message,
        'detail': err_msg,
        'api_trace': trace,
    }, status=http_status)


def _unwrap_data(payload, default=None):
    if isinstance(payload, dict) and 'data' in payload:
        return payload['data']
    return payload if payload is not None else default


def _execute_checkout(client, customer_name, customer_email, items):
    """
    Thực hiện Bước 2 của Bài thực hành số 6:
    1. Kiểm tra thông tin & tổng số lượng tồn kho từng sản phẩm (GET /products/:id)
    2. Tạo đơn hàng (POST /orders)
    3. Thêm từng sản phẩm vào đơn hàng (POST /order_items với skip_stock_deduction=True)
    4. Cập nhật lại số lượng tồn kho của từng sản phẩm (PUT /products/:id)
    Hỗ trợ rollback an toàn nếu bước sau thất bại.
    """
    aggregated_qty = {}
    ordered_pids = []
    for item in items:
        pid = item['product_id']
        qty = int(item['quantity'])
        if pid not in aggregated_qty:
            aggregated_qty[pid] = 0
            ordered_pids.append(pid)
        aggregated_qty[pid] += qty

    products_by_id = {}
    for pid in ordered_pids:
        prod_resp, status_code, err = client.get_product(pid)
        if err or not prod_resp:
            return None, None, _propagate_downstream_error(
                status_code, err, client.trace, 'Không thể kiểm tra sản phẩm từ Product Service.'
            )
        prod_data = _unwrap_data(prod_resp, {})
        available = int(prod_data.get('quantity', 0))
        needed = aggregated_qty[pid]
        if available < needed:
            return None, None, Response({
                'message': 'Không thể tạo đơn hàng do không đủ số lượng tồn kho.',
                'detail': (
                    f"Sản phẩm '{prod_data.get('name', f'#{pid}')}' (ID={pid}) "
                    f"chỉ còn {available} sản phẩm trong kho, yêu cầu đặt {needed}."
                ),
                'api_trace': client.trace,
            }, status=status.HTTP_400_BAD_REQUEST)
        products_by_id[pid] = prod_data

    # Bước 2a: POST /orders
    order_resp, status_code, err = client.create_order(
        customer_name=customer_name,
        customer_email=customer_email,
        status='pending',
    )
    if err or not order_resp:
        return None, None, _propagate_downstream_error(
            status_code, err, client.trace, 'Không thể tạo đơn hàng trên Order Service.'
        )

    created_order = _unwrap_data(order_resp, {})
    order_id = created_order.get('id')
    if not order_id:
        return None, None, Response({
            'message': 'Order Service không trả về ID đơn hàng hợp lệ.',
            'api_trace': client.trace,
        }, status=status.HTTP_502_BAD_GATEWAY)

    # Bước 2b: POST /order_items
    for item in items:
        pid = item['product_id']
        prod_data = products_by_id[pid]
        unit_price = item.get('unit_price')
        if unit_price is None:
            unit_price = Decimal(str(prod_data.get('price', '0.00')))
        else:
            unit_price = Decimal(str(unit_price))

        item_resp, item_status, item_err = client.create_order_item(
            order_id=order_id,
            product_id=pid,
            quantity=int(item['quantity']),
            unit_price=f"{unit_price:.2f}",
            product_name=prod_data.get('name'),
            skip_stock_deduction=True,
        )
        if item_err or not item_resp:
            client.delete_order(order_id)
            return None, None, _propagate_downstream_error(
                item_status, item_err, client.trace, 'Lỗi khi thêm sản phẩm vào đơn hàng (đã rollback đơn hàng).'
            )

    # Bước 2c: PUT /products/:id cập nhật lại số lượng tồn kho
    stock_updates = []
    updated_products = []
    for pid in ordered_pids:
        prod_data = products_by_id[pid]
        old_qty = int(prod_data.get('quantity', 0))
        ordered_qty = aggregated_qty[pid]
        new_qty = old_qty - ordered_qty

        put_payload = {
            'name': prod_data.get('name'),
            'description': prod_data.get('description') or '',
            'price': str(prod_data.get('price')),
            'quantity': new_qty,
        }
        upd_resp, upd_status, upd_err = client.update_product(pid, put_payload)
        if upd_err or not upd_resp:
            # Rollback số lượng các sản phẩm đã cập nhật trước đó và xóa đơn hàng
            for prev in updated_products:
                client.update_product(
                    prev['id'],
                    {
                        'name': prev['name'],
                        'description': prev['description'],
                        'price': prev['price'],
                        'quantity': prev['old_quantity'],
                    },
                    step_label=f"Rollback: Khôi phục tồn kho sản phẩm #{prev['id']}",
                )
            client.delete_order(order_id)
            return None, None, _propagate_downstream_error(
                upd_status, upd_err, client.trace, 'Lỗi cập nhật tồn kho trên Product Service (đã rollback).'
            )

        updated_products.append({
            'id': pid,
            'name': prod_data.get('name'),
            'description': prod_data.get('description') or '',
            'price': str(prod_data.get('price')),
            'old_quantity': old_qty,
        })
        stock_updates.append({
            'product_id': pid,
            'product_name': prod_data.get('name'),
            'old_quantity': old_qty,
            'ordered_quantity': ordered_qty,
            'new_quantity': new_qty,
        })

    # Lấy lại đơn hàng đầy đủ sau khi tính tổng tiền
    final_order_resp, final_status, final_err = client.get_order(order_id)
    if final_err or not final_order_resp:
        final_order = created_order
    else:
        final_order = _unwrap_data(final_order_resp, created_order)

    return final_order, stock_updates, None


def _execute_create_reports(client, order_data, default_cost_ratio=Decimal('0.70'), custom_items=None, allow_duplicate=False):
    """
    Thực hiện Bước 4 của Bài thực hành số 6:
    1. Kiểm tra trạng thái hợp lệ và chống tạo trùng báo cáo
    2. Gọi POST /reports/orders (tạo báo cáo tổng đơn hàng)
    3. Gọi POST /reports/products cho từng sản phẩm với {product_id, total_sold, revenue, cost}
    """
    order_id = order_data.get('id')
    if order_data.get('status') == 'cancelled':
        return None, None, Response({
            'message': 'Không thể tạo báo cáo cho đơn hàng đã hủy.',
            'detail': f"Đơn hàng #{order_id} đang ở trạng thái 'cancelled'.",
            'api_trace': client.trace,
        }, status=status.HTTP_400_BAD_REQUEST)

    order_items = order_data.get('items') or []
    if not order_items and not custom_items:
        return None, None, Response({
            'message': 'Đơn hàng chưa có sản phẩm nào để tạo báo cáo.',
            'detail': f"Đơn hàng #{order_id} không có chi tiết mặt hàng.",
            'api_trace': client.trace,
        }, status=status.HTTP_400_BAD_REQUEST)

    if not allow_duplicate:
        exist_resp, exist_status, exist_err = client.get_order_reports(order_id=order_id)
        if exist_err:
            return None, None, _propagate_downstream_error(
                exist_status, exist_err, client.trace, 'Không thể kiểm tra báo cáo hiện có trên Reporting Service.'
            )
        existing_list = _unwrap_data(exist_resp, [])
        if existing_list:
            return None, None, Response({
                'message': f"Đơn hàng #{order_id} đã có báo cáo (Báo cáo #{existing_list[0].get('id')}).",
                'detail': 'Mỗi đơn hàng chỉ nên tạo một báo cáo để tránh sai lệch thống kê.',
                'existing_report': existing_list[0],
                'api_trace': client.trace,
            }, status=status.HTTP_409_CONFLICT)

    report_items = []
    total_revenue = Decimal('0.00')
    total_cost = Decimal('0.00')

    if custom_items:
        for item in custom_items:
            sold = int(item['total_sold'])
            rev = Decimal(str(item['revenue'])).quantize(Decimal('0.01'))
            cst = Decimal(str(item['cost'])).quantize(Decimal('0.01'))
            total_revenue += rev
            total_cost += cst
            report_items.append({
                'product_id': item['product_id'],
                'total_sold': sold,
                'revenue': rev,
                'cost': cst,
            })
    else:
        ratio = Decimal(str(default_cost_ratio))
        for item in order_items:
            sold = int(item.get('quantity', 1))
            rev = Decimal(str(item.get('total_price', '0.00'))).quantize(Decimal('0.01'))
            cst = (rev * ratio).quantize(Decimal('0.01'))
            total_revenue += rev
            total_cost += cst
            report_items.append({
                'product_id': item.get('product_id'),
                'total_sold': sold,
                'revenue': rev,
                'cost': cst,
            })

    total_profit = total_revenue - total_cost
    margin = ((total_profit / total_revenue) * Decimal('100')).quantize(Decimal('0.01')) if total_revenue > 0 else Decimal('0.00')

    # Bước 4a: POST /reports/orders
    ord_rep_resp, rep_status, rep_err = client.create_order_report(
        order_id=order_id,
        total_cost=f"{total_cost:.2f}",
        auto_create_product_reports=False,
    )
    if rep_err or not ord_rep_resp:
        return None, None, _propagate_downstream_error(
            rep_status, rep_err, client.trace, 'Không thể tạo báo cáo đơn hàng trên Reporting Service.'
        )

    order_report = _unwrap_data(ord_rep_resp, {})
    order_report_id = order_report.get('id')

    # Bước 4b: POST /reports/products cho từng sản phẩm
    created_product_reports = []
    for r_item in report_items:
        pr_resp, pr_status, pr_err = client.create_product_report(
            product_id=r_item['product_id'],
            total_sold=r_item['total_sold'],
            revenue=f"{r_item['revenue']:.2f}",
            cost=f"{r_item['cost']:.2f}",
            order_report_id=order_report_id,
        )
        if pr_err or not pr_resp:
            if order_report_id:
                client.delete_order_report(order_report_id)
            return None, None, _propagate_downstream_error(
                pr_status, pr_err, client.trace, 'Lỗi khi tạo báo cáo sản phẩm (đã rollback báo cáo đơn hàng).'
            )
        created_product_reports.append(_unwrap_data(pr_resp, {}))

    # Tải lại báo cáo đơn hàng đầy đủ kèm product_reports
    if order_report_id:
        detail_resp, _, detail_err = client.get_order_report_detail(order_report_id)
        if not detail_err and detail_resp:
            order_report = _unwrap_data(detail_resp, order_report)

    summary = {
        'total_revenue': f"{total_revenue:.2f}",
        'total_cost': f"{total_cost:.2f}",
        'total_profit': f"{total_profit:.2f}",
        'profit_margin_percent': f"{margin:.2f}",
    }
    return order_report, (created_product_reports, summary), None


# ==============================================================================
# WEB CLIENT UI
# ==============================================================================
def client_app_view(request):
    """
    Giao diện Web Client thân thiện cho người sử dụng (Bài thực hành số 6).
    """
    return render(request, 'sales/index.html')


# ==============================================================================
# WORKFLOW APIs
# ==============================================================================
@extend_schema(
    summary="0. Kiểm tra trạng thái 4 dịch vụ SOA",
    description="Kiểm tra kết nối tới Auth (:8000), Product (:8001), Order (:8002), Reporting (:8003).",
    responses={200: OpenApiResponse(description="Trạng thái sức khỏe các dịch vụ SOA")}
)
@api_view(['GET'])
@permission_classes([AllowAny])
def workflow_health_view(request):
    client = SOAClient()
    services = client.check_services_health()
    all_online = all(item['online'] for item in services.values())
    return Response({
        'status': 'healthy' if all_online else 'degraded',
        'all_online': all_online,
        'services': services,
    }, status=status.HTTP_200_OK)


@extend_schema(
    summary="0b. Đăng nhập hệ thống qua Auth Service (:8000)",
    description="Mã hóa mật khẩu theo chế độ chọn (`base64`, `md5`, `plain`), gọi `POST :8000/login` và xác thực lại qua `POST :8000/auth`.",
    request=WorkflowLoginSerializer,
    responses={
        200: OpenApiResponse(description="Đăng nhập thành công, trả về JWT token và thông tin user"),
        401: OpenApiResponse(description="Sai tài khoản hoặc mật khẩu"),
    },
    examples=[
        OpenApiExample(
            "Đăng nhập tài khoản mẫu",
            value={"userName": "testuser", "password": "123456", "encode_mode": "base64"},
            request_only=True,
        )
    ]
)
@api_view(['POST'])
@permission_classes([AllowAny])
def workflow_login_view(request):
    serializer = WorkflowLoginSerializer(data=request.data)
    if not serializer.is_valid():
        return Response({
            'message': 'Dữ liệu đăng nhập không hợp lệ.',
            'errors': serializer.errors,
        }, status=status.HTTP_400_BAD_REQUEST)

    user_name = serializer.validated_data['userName']
    raw_password = serializer.validated_data['password']
    encode_mode = serializer.validated_data.get('encode_mode', 'base64')

    if encode_mode == 'base64':
        encoded_password = base64.b64encode(raw_password.encode('utf-8')).decode('utf-8')
    elif encode_mode == 'md5':
        encoded_password = hashlib.md5(raw_password.encode('utf-8')).hexdigest()
    else:
        encoded_password = raw_password

    client = SOAClient()
    login_resp, status_code, err = client.login(user_name, encoded_password)
    if err or not login_resp:
        return _propagate_downstream_error(
            status_code, err, client.trace, 'Đăng nhập thất bại tại Auth Service.'
        )

    token = login_resp.get('token')
    token_verified = False
    if token:
        verify_resp, v_status, v_err = client.verify_token(token)
        token_verified = bool(not v_err and isinstance(verify_resp, dict) and verify_resp.get('valid'))

    return Response({
        'message': 'Đăng nhập thành công.',
        'token': token,
        'user': login_resp.get('user'),
        'encode_mode': encode_mode,
        'token_verified': token_verified,
        'api_trace': client.trace,
    }, status=status.HTTP_200_OK)


@extend_schema(
    summary="Bước 1: Lấy danh sách sản phẩm cho khách hàng chọn",
    description="Gọi `GET :8001/products` kèm hỗ trợ tìm kiếm `?search=...` và gắn trạng thái tồn kho (`in_stock`, `low_stock`, `out_of_stock`).",
    parameters=[
        OpenApiParameter(name='search', type=str, location=OpenApiParameter.QUERY, required=False)
    ],
    responses={
        200: OpenApiResponse(description="Danh sách sản phẩm thành công"),
        401: OpenApiResponse(description="Chưa đăng nhập hoặc token không hợp lệ"),
    }
)
@api_view(['GET'])
@permission_classes([AllowAny])
def workflow_products_view(request):
    token, auth_err_resp = _require_token(request)
    if auth_err_resp:
        return auth_err_resp

    search = request.GET.get('search', '').strip() or None
    client = SOAClient(token=token)
    prod_resp, status_code, err = client.get_products(search=search)
    if err or prod_resp is None:
        return _propagate_downstream_error(
            status_code, err, client.trace, 'Không thể lấy danh sách sản phẩm từ Product Service.'
        )

    raw_products = _unwrap_data(prod_resp, [])
    enriched = []
    for p in raw_products:
        qty = int(p.get('quantity', 0))
        if qty <= 0:
            stock_status = 'out_of_stock'
        elif qty <= 5:
            stock_status = 'low_stock'
        else:
            stock_status = 'in_stock'
        item = dict(p)
        item['stock_status'] = stock_status
        enriched.append(item)

    return Response({
        'message': 'Lấy danh sách sản phẩm thành công.',
        'total': len(enriched),
        'data': enriched,
        'api_trace': client.trace,
    }, status=status.HTTP_200_OK)


@extend_schema(
    summary="Danh sách đơn hàng kèm trạng thái báo cáo",
    description="Gọi `GET :8002/orders` và đối chiếu `GET :8003/reports/orders` để biết đơn nào đã tạo báo cáo.",
    parameters=[
        OpenApiParameter(name='status', type=str, location=OpenApiParameter.QUERY, required=False),
        OpenApiParameter(name='search', type=str, location=OpenApiParameter.QUERY, required=False),
    ],
    responses={200: OpenApiResponse(description="Danh sách đơn hàng thành công")}
)
@api_view(['GET'])
@permission_classes([AllowAny])
def workflow_orders_view(request):
    token, auth_err_resp = _require_token(request)
    if auth_err_resp:
        return auth_err_resp

    status_filter = request.GET.get('status', '').strip().lower() or None
    search = request.GET.get('search', '').strip() or None

    client = SOAClient(token=token)
    ord_resp, status_code, err = client.get_orders(status_filter=status_filter, search=search)
    if err or ord_resp is None:
        return _propagate_downstream_error(
            status_code, err, client.trace, 'Không thể lấy danh sách đơn hàng từ Order Service.'
        )

    orders_list = _unwrap_data(ord_resp, [])

    # Đối chiếu danh sách báo cáo đơn hàng (nếu Reporting Service đang hoạt động)
    report_map = {}
    rep_resp, _, rep_err = client.get_order_reports()
    if not rep_err and rep_resp is not None:
        for rep in _unwrap_data(rep_resp, []):
            oid = rep.get('order_id')
            if oid is not None and oid not in report_map:
                report_map[oid] = rep.get('id')

    enriched = []
    for o in orders_list:
        oid = o.get('id')
        item = dict(o)
        item['has_report'] = oid in report_map
        item['report_id'] = report_map.get(oid)
        enriched.append(item)

    return Response({
        'message': 'Lấy danh sách đơn hàng thành công.',
        'total': len(enriched),
        'data': enriched,
        'api_trace': client.trace,
    }, status=status.HTTP_200_OK)


@extend_schema(
    summary="Bước 2: Tạo đơn hàng, thêm chi tiết mặt hàng & cập nhật tồn kho",
    description=(
        "Điều phối chuỗi API theo đúng Bài 6:\n"
        "1. Kiểm tra tồn kho (`GET :8001/products/:id`)\n"
        "2. Tạo đơn hàng (`POST :8002/orders`)\n"
        "3. Thêm sản phẩm vào đơn (`POST :8002/order_items`)\n"
        "4. Cập nhật lại số lượng tồn kho (`PUT :8001/products/:id`)"
    ),
    request=CheckoutOrderSerializer,
    responses={
        201: OpenApiResponse(description="Tạo đơn hàng và trừ tồn kho thành công"),
        400: OpenApiResponse(description="Dữ liệu không hợp lệ hoặc không đủ tồn kho"),
        401: OpenApiResponse(description="Chưa xác thực"),
    }
)
@api_view(['POST'])
@permission_classes([AllowAny])
def workflow_checkout_view(request):
    token, auth_err_resp = _require_token(request)
    if auth_err_resp:
        return auth_err_resp

    serializer = CheckoutOrderSerializer(data=request.data)
    if not serializer.is_valid():
        return Response({
            'message': 'Dữ liệu đặt hàng không hợp lệ.',
            'errors': serializer.errors,
        }, status=status.HTTP_400_BAD_REQUEST)

    data = serializer.validated_data
    client = SOAClient(token=token)
    final_order, stock_updates, err_resp = _execute_checkout(
        client=client,
        customer_name=data['customer_name'],
        customer_email=data['customer_email'],
        items=data['items'],
    )
    if err_resp is not None:
        return err_resp

    return Response({
        'message': 'Tạo đơn hàng và cập nhật tồn kho thành công.',
        'order': final_order,
        'stock_updates': stock_updates,
        'api_trace': client.trace,
    }, status=status.HTTP_201_CREATED)


@extend_schema(
    summary="Bước 3: Cập nhật trạng thái đơn hàng sau thanh toán & vận chuyển",
    description="Gọi `PUT :8002/orders/:id` để chuyển trạng thái đơn hàng (ví dụ: `completed`).",
    request=OrderStatusUpdateSerializer,
    responses={
        200: OpenApiResponse(description="Cập nhật trạng thái thành công"),
        400: OpenApiResponse(description="Trạng thái không hợp lệ"),
        404: OpenApiResponse(description="Không tìm thấy đơn hàng"),
    }
)
@api_view(['PUT', 'PATCH'])
@permission_classes([AllowAny])
def workflow_update_order_status_view(request, order_id):
    token, auth_err_resp = _require_token(request)
    if auth_err_resp:
        return auth_err_resp

    serializer = OrderStatusUpdateSerializer(data=request.data)
    if not serializer.is_valid():
        return Response({
            'message': 'Dữ liệu cập nhật trạng thái không hợp lệ.',
            'errors': serializer.errors,
        }, status=status.HTTP_400_BAD_REQUEST)

    new_status = serializer.validated_data['status']
    payment_method = serializer.validated_data.get('payment_method') or 'Thanh toán trực tuyến (Mô phỏng)'
    shipping_provider = serializer.validated_data.get('shipping_provider') or 'Giao Hàng Nhanh (Mô phỏng)'

    client = SOAClient(token=token)
    cur_resp, cur_status, cur_err = client.get_order(order_id)
    if cur_err or not cur_resp:
        return _propagate_downstream_error(
            cur_status, cur_err, client.trace, 'Không tìm thấy đơn hàng cần cập nhật.'
        )

    cur_order = _unwrap_data(cur_resp, {})
    if cur_order.get('status') == 'cancelled' and new_status == 'completed':
        return Response({
            'message': 'Không thể hoàn thành đơn hàng đã hủy.',
            'detail': f"Đơn hàng #{order_id} hiện đang ở trạng thái 'cancelled'.",
            'api_trace': client.trace,
        }, status=status.HTTP_400_BAD_REQUEST)

    upd_resp, upd_status, upd_err = client.update_order_status(order_id, new_status)
    if upd_err or not upd_resp:
        return _propagate_downstream_error(
            upd_status, upd_err, client.trace, 'Không thể cập nhật trạng thái đơn hàng.'
        )

    updated_order = _unwrap_data(upd_resp, {})
    third_party_simulation = {
        'payment_status': 'paid' if new_status == 'completed' else ('refunded' if new_status == 'cancelled' else 'pending'),
        'payment_method': payment_method,
        'shipping_status': 'delivered' if new_status == 'completed' else ('cancelled' if new_status == 'cancelled' else 'preparing'),
        'shipping_provider': shipping_provider,
    }

    return Response({
        'message': f"Cập nhật trạng thái đơn hàng #{order_id} sang '{new_status}' thành công.",
        'order': updated_order,
        'third_party_simulation': third_party_simulation,
        'api_trace': client.trace,
    }, status=status.HTTP_200_OK)


@extend_schema(
    summary="Bước 4: Tạo báo cáo đơn hàng và sản phẩm",
    description=(
        "Gọi `POST :8003/reports/orders` rồi gọi `POST :8003/reports/products` cho từng sản phẩm "
        "với tham số `{product_id, total_sold, revenue, cost}`."
    ),
    request=CreateWorkflowReportSerializer,
    responses={
        201: OpenApiResponse(description="Tạo báo cáo thành công"),
        400: OpenApiResponse(description="Dữ liệu không hợp lệ"),
        404: OpenApiResponse(description="Không tìm thấy đơn hàng"),
        409: OpenApiResponse(description="Đơn hàng đã có báo cáo trước đó"),
    }
)
@api_view(['POST'])
@permission_classes([AllowAny])
def workflow_create_reports_view(request, order_id):
    token, auth_err_resp = _require_token(request)
    if auth_err_resp:
        return auth_err_resp

    serializer = CreateWorkflowReportSerializer(data=request.data)
    if not serializer.is_valid():
        return Response({
            'message': 'Dữ liệu tạo báo cáo không hợp lệ.',
            'errors': serializer.errors,
        }, status=status.HTTP_400_BAD_REQUEST)

    vdata = serializer.validated_data
    client = SOAClient(token=token)

    ord_resp, ord_status, ord_err = client.get_order(order_id)
    if ord_err or not ord_resp:
        return _propagate_downstream_error(
            ord_status, ord_err, client.trace, 'Không thể lấy thông tin đơn hàng từ Order Service.'
        )

    order_data = _unwrap_data(ord_resp, {})
    order_report, extra, err_resp = _execute_create_reports(
        client=client,
        order_data=order_data,
        default_cost_ratio=vdata.get('default_cost_ratio', Decimal('0.70')),
        custom_items=vdata.get('items'),
        allow_duplicate=vdata.get('allow_duplicate', False),
    )
    if err_resp is not None:
        return err_resp

    product_reports, summary = extra
    return Response({
        'message': f"Tạo báo cáo cho đơn hàng #{order_id} thành công.",
        'order_report': order_report,
        'product_reports': product_reports,
        'summary': summary,
        'api_trace': client.trace,
    }, status=status.HTTP_201_CREATED)


@extend_schema(
    summary="Bước 5: Tổng hợp thống kê bán hàng (Dashboard KPI & Biểu đồ)",
    description="Gọi `GET :8003/reports/orders`, `GET :8003/reports/products`, đối chiếu tên sản phẩm từ `:8001/products` và khách hàng từ `:8002/orders`.",
    responses={200: OpenApiResponse(description="Thống kê bán hàng tổng hợp thành công")}
)
@api_view(['GET'])
@permission_classes([AllowAny])
def workflow_statistics_view(request):
    token, auth_err_resp = _require_token(request)
    if auth_err_resp:
        return auth_err_resp

    client = SOAClient(token=token)

    ord_rep_resp, ord_rep_status, ord_rep_err = client.get_order_reports()
    if ord_rep_err or ord_rep_resp is None:
        return _propagate_downstream_error(
            ord_rep_status, ord_rep_err, client.trace, 'Không thể lấy báo cáo đơn hàng từ Reporting Service.'
        )

    prod_rep_resp, prod_rep_status, prod_rep_err = client.get_product_reports()
    if prod_rep_err or prod_rep_resp is None:
        return _propagate_downstream_error(
            prod_rep_status, prod_rep_err, client.trace, 'Không thể lấy báo cáo sản phẩm từ Reporting Service.'
        )

    order_reports = _unwrap_data(ord_rep_resp, [])
    product_reports = _unwrap_data(prod_rep_resp, [])

    # Lấy dữ liệu tên sản phẩm và đơn hàng để làm giàu báo cáo hiển thị thân thiện
    products_map = {}
    prod_resp, _, prod_err = client.get_products()
    if not prod_err and prod_resp is not None:
        for p in _unwrap_data(prod_resp, []):
            products_map[p.get('id')] = p

    orders_map = {}
    orders_resp, _, orders_err = client.get_orders()
    if not orders_err and orders_resp is not None:
        for o in _unwrap_data(orders_resp, []):
            orders_map[o.get('id')] = o

    # Tính KPI chính xác bằng Decimal
    total_revenue = Decimal('0.00')
    total_cost = Decimal('0.00')
    total_profit = Decimal('0.00')
    total_units_sold = 0

    order_reports_revenue = Decimal('0.00')
    order_reports_cost = Decimal('0.00')
    order_reports_profit = Decimal('0.00')

    enriched_order_reports = []
    for rep in order_reports:
        rev = Decimal(str(rep.get('total_revenue', '0.00')))
        cst = Decimal(str(rep.get('total_cost', '0.00')))
        prf = Decimal(str(rep.get('total_profit', rev - cst)))
        order_reports_revenue += rev
        order_reports_cost += cst
        order_reports_profit += prf

        # Nếu OrderReport không có product_reports con, cộng trực tiếp vào KPI tổng
        if not rep.get('product_reports'):
            total_revenue += rev
            total_cost += cst
            total_profit += prf

        order_info = orders_map.get(rep.get('order_id'), {})
        item = dict(rep)
        item['customer_name'] = order_info.get('customer_name')
        item['customer_email'] = order_info.get('customer_email')
        item['order_status'] = order_info.get('status')
        enriched_order_reports.append(item)

    product_agg = {}
    enriched_product_reports = []
    for pr in product_reports:
        pid = pr.get('product_id')
        sold = int(pr.get('total_sold', 0))
        rev = Decimal(str(pr.get('revenue', '0.00')))
        cst = Decimal(str(pr.get('cost', '0.00')))
        prf = Decimal(str(pr.get('profit', rev - cst)))

        total_units_sold += sold
        total_revenue += rev
        total_cost += cst
        total_profit += prf

        p_info = products_map.get(pid, {})
        p_name = p_info.get('name') or f"Sản phẩm #{pid}"
        item = dict(pr)
        item['product_name'] = p_name
        item['current_stock'] = p_info.get('quantity')
        enriched_product_reports.append(item)

        if pid not in product_agg:
            product_agg[pid] = {
                'product_id': pid,
                'product_name': p_name,
                'current_stock': p_info.get('quantity'),
                'total_sold': 0,
                'total_revenue': Decimal('0.00'),
                'total_cost': Decimal('0.00'),
                'total_profit': Decimal('0.00'),
            }
        product_agg[pid]['total_sold'] += sold
        product_agg[pid]['total_revenue'] += rev
        product_agg[pid]['total_cost'] += cst
        product_agg[pid]['total_profit'] += prf

    margin = (
        ((total_profit / total_revenue) * Decimal('100')).quantize(Decimal('0.01'))
        if total_revenue > 0
        else Decimal('0.00')
    )

    product_summary = []
    for pid, agg in product_agg.items():
        agg_rev = agg['total_revenue']
        agg_prf = agg['total_profit']
        agg_margin = (
            ((agg_prf / agg_rev) * Decimal('100')).quantize(Decimal('0.01'))
            if agg_rev > 0
            else Decimal('0.00')
        )
        product_summary.append({
            'product_id': agg['product_id'],
            'product_name': agg['product_name'],
            'current_stock': agg['current_stock'],
            'total_sold': agg['total_sold'],
            'total_revenue': f"{agg_rev:.2f}",
            'total_cost': f"{agg['total_cost']:.2f}",
            'total_profit': f"{agg_prf:.2f}",
            'profit_margin_percent': f"{agg_margin:.2f}",
        })
    product_summary.sort(key=lambda x: Decimal(x['total_revenue']), reverse=True)

    return Response({
        'message': 'Tổng hợp thống kê bán hàng thành công.',
        'kpi': {
            'total_revenue': f"{total_revenue:.2f}",
            'total_cost': f"{total_cost:.2f}",
            'total_profit': f"{total_profit:.2f}",
            'profit_margin_percent': f"{margin:.2f}",
            'total_units_sold': total_units_sold,
            'total_order_reports': len(order_reports),
            'total_product_reports': len(product_reports),
            'order_reports_revenue': f"{order_reports_revenue:.2f}",
            'order_reports_cost': f"{order_reports_cost:.2f}",
            'order_reports_profit': f"{order_reports_profit:.2f}",
        },
        'order_reports': enriched_order_reports,
        'product_reports': enriched_product_reports,
        'product_summary': product_summary,
        'api_trace': client.trace,
    }, status=status.HTTP_200_OK)


@extend_schema(
    summary="Bước 5b: Chi tiết báo cáo đơn hàng theo ID",
    description="Gọi `GET :8003/reports/orders/<id>` và bổ sung thông tin đơn hàng từ `:8002/orders/<order_id>`.",
    responses={
        200: OpenApiResponse(description="Chi tiết báo cáo đơn hàng"),
        404: OpenApiResponse(description="Không tìm thấy báo cáo"),
    }
)
@api_view(['GET'])
@permission_classes([AllowAny])
def workflow_order_report_detail_view(request, report_id):
    token, auth_err_resp = _require_token(request)
    if auth_err_resp:
        return auth_err_resp

    client = SOAClient(token=token)
    rep_resp, rep_status, rep_err = client.get_order_report_detail(report_id)
    if rep_err or not rep_resp:
        return _propagate_downstream_error(
            rep_status, rep_err, client.trace, 'Không tìm thấy báo cáo đơn hàng.'
        )

    rep_data = _unwrap_data(rep_resp, {})
    order_info = None
    if rep_data.get('order_id'):
        ord_resp, _, ord_err = client.get_order(rep_data['order_id'])
        if not ord_err and ord_resp:
            order_info = _unwrap_data(ord_resp)

    return Response({
        'message': 'Lấy chi tiết báo cáo đơn hàng thành công.',
        'data': rep_data,
        'order_info': order_info,
        'api_trace': client.trace,
    }, status=status.HTTP_200_OK)


@extend_schema(
    summary="Bước 5c: Chi tiết báo cáo sản phẩm theo ID",
    description="Gọi `GET :8003/reports/products/<id>` và bổ sung thông tin sản phẩm từ `:8001/products/<product_id>`.",
    responses={
        200: OpenApiResponse(description="Chi tiết báo cáo sản phẩm"),
        404: OpenApiResponse(description="Không tìm thấy báo cáo sản phẩm"),
    }
)
@api_view(['GET'])
@permission_classes([AllowAny])
def workflow_product_report_detail_view(request, report_id):
    token, auth_err_resp = _require_token(request)
    if auth_err_resp:
        return auth_err_resp

    client = SOAClient(token=token)
    rep_resp, rep_status, rep_err = client.get_product_report_detail(report_id)
    if rep_err or not rep_resp:
        return _propagate_downstream_error(
            rep_status, rep_err, client.trace, 'Không tìm thấy báo cáo sản phẩm.'
        )

    rep_data = _unwrap_data(rep_resp, {})
    product_info = None
    if rep_data.get('product_id'):
        prod_resp, _, prod_err = client.get_product(rep_data['product_id'])
        if not prod_err and prod_resp:
            product_info = _unwrap_data(prod_resp)

    return Response({
        'message': 'Lấy chi tiết báo cáo sản phẩm thành công.',
        'data': rep_data,
        'product_info': product_info,
        'api_trace': client.trace,
    }, status=status.HTTP_200_OK)


@extend_schema(
    summary="Chạy trọn vẹn quy trình 5 bước (End-to-End Orchestration)",
    description=(
        "Tự động thực thi toàn bộ quy trình Bài thực hành số 6:\n"
        "1. Duyệt & kiểm tra tồn kho sản phẩm (`GET /products` & `GET /products/:id`)\n"
        "2. Tạo đơn hàng, chi tiết đơn hàng & cập nhật tồn kho (`POST /orders`, `POST /order_items`, `PUT /products/:id`)\n"
        "3. Cập nhật trạng thái hoàn thành (`PUT /orders/:id`)\n"
        "4. Tạo báo cáo đơn hàng & sản phẩm (`POST /reports/orders`, `POST /reports/products`)\n"
        "5. Truy xuất thống kê báo cáo vừa tạo (`GET /reports/orders/:id`, `GET /reports/products/:id`)"
    ),
    request=FullPurchaseWorkflowSerializer,
    responses={
        201: OpenApiResponse(description="Hoàn tất toàn bộ quy trình bán hàng 5 bước"),
        400: OpenApiResponse(description="Dữ liệu không hợp lệ hoặc không đủ tồn kho"),
        401: OpenApiResponse(description="Chưa xác thực"),
    }
)
@api_view(['POST'])
@permission_classes([AllowAny])
def workflow_full_purchase_view(request):
    token, auth_err_resp = _require_token(request)
    if auth_err_resp:
        return auth_err_resp

    serializer = FullPurchaseWorkflowSerializer(data=request.data)
    if not serializer.is_valid():
        return Response({
            'message': 'Dữ liệu đầu vào quy trình không hợp lệ.',
            'errors': serializer.errors,
        }, status=status.HTTP_400_BAD_REQUEST)

    vdata = serializer.validated_data
    client = SOAClient(token=token)

    # Bước 1: Lấy danh sách sản phẩm (minh họa bước chọn sản phẩm)
    _, prod_list_status, prod_list_err = client.get_products()
    if prod_list_err:
        return _propagate_downstream_error(
            prod_list_status, prod_list_err, client.trace, 'Không thể truy vấn Product Service.'
        )

    # Bước 2: Tạo đơn hàng, mặt hàng & trừ kho
    order, stock_updates, err_resp = _execute_checkout(
        client=client,
        customer_name=vdata['customer_name'],
        customer_email=vdata['customer_email'],
        items=vdata['items'],
    )
    if err_resp is not None:
        return err_resp

    order_id = order['id']

    # Bước 3: Cập nhật trạng thái sang completed (nếu bật auto_complete)
    if vdata.get('auto_complete', True):
        upd_resp, upd_status, upd_err = client.update_order_status(order_id, 'completed')
        if upd_err or not upd_resp:
            return _propagate_downstream_error(
                upd_status, upd_err, client.trace, 'Đơn hàng đã tạo nhưng lỗi khi cập nhật trạng thái hoàn thành.'
            )
        order = _unwrap_data(upd_resp, order)

    # Bước 4 & 5: Tạo báo cáo và đối soát thống kê (nếu bật auto_report)
    order_report = None
    product_reports = []
    report_summary = None
    verified_product_report = None

    if vdata.get('auto_report', True):
        order_report, extra, rep_err_resp = _execute_create_reports(
            client=client,
            order_data=order,
            default_cost_ratio=vdata.get('default_cost_ratio', Decimal('0.70')),
        )
        if rep_err_resp is not None:
            return rep_err_resp
        product_reports, report_summary = extra

        if product_reports and product_reports[0].get('id'):
            pr_det_resp, _, pr_det_err = client.get_product_report_detail(product_reports[0]['id'])
            if not pr_det_err and pr_det_resp:
                verified_product_report = _unwrap_data(pr_det_resp)

    return Response({
        'message': 'Hoàn tất toàn bộ quy trình mua hàng, thanh toán và báo cáo SOA.',
        'order': order,
        'stock_updates': stock_updates,
        'order_report': order_report,
        'product_reports': product_reports,
        'report_summary': report_summary,
        'verified_product_report': verified_product_report,
        'api_trace': client.trace,
    }, status=status.HTTP_201_CREATED)
