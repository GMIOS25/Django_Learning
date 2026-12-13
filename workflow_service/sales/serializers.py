from decimal import Decimal
from rest_framework import serializers


class WorkflowLoginSerializer(serializers.Serializer):
    """
    Serializer đăng nhập qua Workflow Service (chuyển tiếp sang Auth Service :8000).
    """
    userName = serializers.CharField(
        max_length=255,
        help_text='Tên đăng nhập tài khoản (ví dụ: testuser)'
    )
    password = serializers.CharField(
        max_length=255,
        help_text='Mật khẩu người dùng'
    )
    encode_mode = serializers.ChoiceField(
        choices=[('base64', 'Base64'), ('md5', 'MD5'), ('plain', 'Plain Text')],
        default='base64',
        required=False,
        help_text='Phương thức mã hóa mật khẩu gửi tới Auth Service (mặc định: base64)'
    )

    def validate_userName(self, value):
        if not value or not value.strip():
            raise serializers.ValidationError("Tên đăng nhập không được để trống.")
        return value.strip()


class CheckoutItemInputSerializer(serializers.Serializer):
    """
    Thông tin một sản phẩm khách hàng chọn mua trong bước tạo đơn hàng.
    """
    product_id = serializers.IntegerField(
        min_value=1,
        help_text='ID sản phẩm từ Product Service'
    )
    quantity = serializers.IntegerField(
        min_value=1,
        help_text='Số lượng sản phẩm khách hàng muốn đặt (>= 1)'
    )
    unit_price = serializers.DecimalField(
        max_digits=14,
        decimal_places=2,
        required=False,
        min_value=Decimal('0.00'),
        help_text='Giá sản phẩm tại thời điểm đặt hàng (tùy chọn, mặc định lấy từ Product Service)'
    )


class CheckoutOrderSerializer(serializers.Serializer):
    """
    Dữ liệu tạo đơn hàng (Bước 2: POST /orders -> POST /order_items -> PUT /products/:id).
    """
    customer_name = serializers.CharField(
        max_length=255,
        help_text='Tên khách hàng'
    )
    customer_email = serializers.EmailField(
        help_text='Email của khách hàng'
    )
    items = CheckoutItemInputSerializer(
        many=True,
        min_length=1,
        help_text='Danh sách sản phẩm đặt mua'
    )

    def validate_customer_name(self, value):
        if not value or not value.strip():
            raise serializers.ValidationError("Tên khách hàng không được để trống.")
        return value.strip()


class OrderStatusUpdateSerializer(serializers.Serializer):
    """
    Cập nhật trạng thái đơn hàng sau khi thanh toán & vận chuyển (Bước 3: PUT /orders/:id).
    """
    status = serializers.ChoiceField(
        choices=[('pending', 'Pending'), ('completed', 'Completed'), ('cancelled', 'Cancelled')],
        help_text='Trạng thái mới của đơn hàng (ví dụ: completed)'
    )
    payment_method = serializers.CharField(
        max_length=100,
        required=False,
        allow_blank=True,
        help_text='Phương thức thanh toán bên thứ 3 (mô phỏng)'
    )
    shipping_provider = serializers.CharField(
        max_length=100,
        required=False,
        allow_blank=True,
        help_text='Đơn vị vận chuyển bên thứ 3 (mô phỏng)'
    )


class ReportProductItemInputSerializer(serializers.Serializer):
    """
    Thông số tạo báo cáo sản phẩm theo đúng đặc tả Bài thực hành số 6.
    """
    product_id = serializers.IntegerField(
        min_value=1,
        help_text='ID của sản phẩm'
    )
    total_sold = serializers.IntegerField(
        min_value=1,
        help_text='Số lượng sản phẩm đã bán'
    )
    revenue = serializers.DecimalField(
        max_digits=14,
        decimal_places=2,
        min_value=Decimal('0.00'),
        help_text='Doanh thu sản phẩm tại thời điểm đặt hàng'
    )
    cost = serializers.DecimalField(
        max_digits=14,
        decimal_places=2,
        min_value=Decimal('0.00'),
        help_text='Giá gốc của sản phẩm'
    )


class CreateWorkflowReportSerializer(serializers.Serializer):
    """
    Tạo báo cáo cho đơn hàng và sản phẩm (Bước 4: POST /reports/orders + POST /reports/products).
    """
    default_cost_ratio = serializers.DecimalField(
        max_digits=5,
        decimal_places=2,
        required=False,
        default=Decimal('0.70'),
        min_value=Decimal('0.00'),
        max_value=Decimal('1.00'),
        help_text='Tỷ lệ giá gốc mặc định trên doanh thu (mặc định 0.70 = 70%) khi không truyền chi tiết items'
    )
    items = ReportProductItemInputSerializer(
        many=True,
        required=False,
        help_text='Tùy chọn: danh sách {product_id, total_sold, revenue, cost} do client truyền lên'
    )
    allow_duplicate = serializers.BooleanField(
        required=False,
        default=False,
        help_text='Cho phép tạo lại báo cáo nếu đơn hàng đã có báo cáo trước đó'
    )


class FullPurchaseWorkflowSerializer(serializers.Serializer):
    """
    Chạy trọn vẹn quy trình 5 bước của Bài thực hành số 6 trong 1 yêu cầu duy nhất.
    """
    customer_name = serializers.CharField(
        max_length=255,
        help_text='Tên khách hàng'
    )
    customer_email = serializers.EmailField(
        help_text='Email của khách hàng'
    )
    items = CheckoutItemInputSerializer(
        many=True,
        min_length=1,
        help_text='Danh sách sản phẩm đặt mua'
    )
    default_cost_ratio = serializers.DecimalField(
        max_digits=5,
        decimal_places=2,
        required=False,
        default=Decimal('0.70'),
        min_value=Decimal('0.00'),
        max_value=Decimal('1.00'),
        help_text='Tỷ lệ giá gốc trên doanh thu (mặc định 0.70)'
    )
    payment_method = serializers.CharField(
        max_length=100,
        required=False,
        allow_blank=True,
        help_text='Phương thức thanh toán (mô phỏng)'
    )
    shipping_provider = serializers.CharField(
        max_length=100,
        required=False,
        allow_blank=True,
        help_text='Đơn vị vận chuyển (mô phỏng)'
    )
    auto_complete = serializers.BooleanField(
        required=False,
        default=True,
        help_text='Tự động cập nhật trạng thái đơn sang completed (Bước 3)'
    )
    auto_report = serializers.BooleanField(
        required=False,
        default=True,
        help_text='Tự động tạo báo cáo đơn hàng & sản phẩm và lấy thống kê (Bước 4 & 5)'
    )

    def validate_customer_name(self, value):
        if not value or not value.strip():
            raise serializers.ValidationError("Tên khách hàng không được để trống.")
        return value.strip()
