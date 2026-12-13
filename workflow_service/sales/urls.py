from django.urls import re_path
from .views import (
    workflow_health_view,
    workflow_login_view,
    workflow_products_view,
    workflow_orders_view,
    workflow_checkout_view,
    workflow_update_order_status_view,
    workflow_create_reports_view,
    workflow_statistics_view,
    workflow_order_report_detail_view,
    workflow_product_report_detail_view,
    workflow_full_purchase_view,
)

urlpatterns = [
    re_path(r'^workflow/health/?$', workflow_health_view, name='workflow_health'),
    re_path(r'^workflow/login/?$', workflow_login_view, name='workflow_login'),
    re_path(r'^workflow/products/?$', workflow_products_view, name='workflow_products'),
    re_path(r'^workflow/orders/?$', workflow_orders_view, name='workflow_orders'),
    re_path(r'^workflow/orders/checkout/?$', workflow_checkout_view, name='workflow_checkout'),
    re_path(r'^workflow/orders/(?P<order_id>\d+)/status/?$', workflow_update_order_status_view, name='workflow_order_status'),
    re_path(r'^workflow/orders/(?P<order_id>\d+)/reports/?$', workflow_create_reports_view, name='workflow_order_reports'),
    re_path(r'^workflow/statistics/?$', workflow_statistics_view, name='workflow_statistics'),
    re_path(r'^workflow/statistics/orders/(?P<report_id>\d+)/?$', workflow_order_report_detail_view, name='workflow_order_report_detail'),
    re_path(r'^workflow/statistics/products/(?P<report_id>\d+)/?$', workflow_product_report_detail_view, name='workflow_product_report_detail'),
    re_path(r'^workflow/full-purchase/?$', workflow_full_purchase_view, name='workflow_full_purchase'),
]
