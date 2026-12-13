from django.conf import settings
from django.contrib import admin
from django.http import JsonResponse
from django.urls import path, include
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView

from sales.views import client_app_view


def service_info_view(request):
    """
    Endpoint thông tin dịch vụ điều phối quy trình bán hàng (SOA Workflow Service - Bài Thực Hành Số 6).
    """
    return JsonResponse({
        'service': 'Sales Workflow & Client Service',
        'description': 'Bài thực hành số 6 - Kết nối quy trình và kiểm thử các dịch vụ SOA',
        'port': 8004,
        'status': 'running',
        'connected_services': {
            'auth_service': getattr(settings, 'AUTH_SERVICE_BASE_URL', 'http://127.0.0.1:8000'),
            'product_service': getattr(settings, 'PRODUCT_SERVICE_BASE_URL', 'http://127.0.0.1:8001'),
            'order_service': getattr(settings, 'ORDER_SERVICE_BASE_URL', 'http://127.0.0.1:8002'),
            'report_service': getattr(settings, 'REPORT_SERVICE_BASE_URL', 'http://127.0.0.1:8003'),
        },
        'endpoints': {
            'web_client_ui': 'GET /',
            'health_check': 'GET /workflow/health',
            'login': 'POST /workflow/login',
            'products': 'GET /workflow/products',
            'orders': 'GET /workflow/orders',
            'checkout': 'POST /workflow/orders/checkout',
            'update_order_status': 'PUT /workflow/orders/<order_id>/status',
            'create_reports': 'POST /workflow/orders/<order_id>/reports',
            'statistics': 'GET /workflow/statistics',
            'order_report_detail': 'GET /workflow/statistics/orders/<report_id>',
            'product_report_detail': 'GET /workflow/statistics/products/<report_id>',
            'full_purchase': 'POST /workflow/full-purchase',
            'swagger_docs': '/swagger/',
            'openapi_schema': '/api/schema/',
        }
    })


urlpatterns = [
    path('admin/', admin.site.urls),
    path('api/schema/', SpectacularAPIView.as_view(), name='schema'),
    path('swagger/', SpectacularSwaggerView.as_view(url_name='schema'), name='swagger-ui'),
    path('docs/', SpectacularSwaggerView.as_view(url_name='schema'), name='docs'),
    path('service-info/', service_info_view, name='service_info'),
    path('', client_app_view, name='client_app'),
    path('', include('sales.urls')),
    path('api/', include('sales.urls')),
]
