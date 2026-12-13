import os
from pathlib import Path

# Build paths inside the project like this: BASE_DIR / 'subdir'.
BASE_DIR = Path(__file__).resolve().parent.parent

# SECURITY WARNING: keep the secret key used in production secret!
SECRET_KEY = os.environ.get(
    'WORKFLOW_SERVICE_SECRET_KEY',
    'workflow-service-insecure-key-soa-lab6-m5#8@v^9505!'
)

# SECURITY WARNING: don't run with debug turned on in production!
DEBUG = True

ALLOWED_HOSTS = ['*']


# Application definition
INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'rest_framework',
    'drf_spectacular',
    'sales.apps.SalesConfig',
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'workflow_project.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

WSGI_APPLICATION = 'workflow_project.wsgi.application'
ASGI_APPLICATION = 'workflow_project.asgi.application'


# Cơ sở dữ liệu nội bộ tối thiểu cho Django session/test (Service 5 là Orchestrator thuần SOA)
DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.sqlite3',
        'NAME': os.environ.get('WORKFLOW_DB_PATH', str(BASE_DIR / 'workflow_db.sqlite3')),
    }
}


# Password validation
AUTH_PASSWORD_VALIDATORS = [
    {
        'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator',
    },
]


# Internationalization
LANGUAGE_CODE = 'en-us'
TIME_ZONE = 'UTC'
USE_I18N = True
USE_TZ = True


# Static files (CSS, JavaScript, Images)
STATIC_URL = 'static/'
DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'


# Cấu hình Django REST Framework
REST_FRAMEWORK = {
    'DEFAULT_SCHEMA_CLASS': 'drf_spectacular.openapi.AutoSchema',
}

# Cấu hình drf-spectacular & Swagger UI
SPECTACULAR_SETTINGS = {
    'TITLE': 'Sales Workflow & Client Service (SOA - Bài Thực Hành Số 6)',
    'DESCRIPTION': (
        'Dịch vụ điều phối quy trình bán hàng (Orchestrator) và giao diện Web Client thân thiện chạy trên cổng 8004.\n'
        'Kết nối toàn bộ 4 dịch vụ SOA trước đó:\n'
        '- Auth Service (cổng 8000): Đăng nhập & thẩm định JWT.\n'
        '- Product Service (cổng 8001): Danh sách sản phẩm & cập nhật số lượng tồn kho.\n'
        '- Order Service (cổng 8002): Tạo đơn hàng, chi tiết mặt hàng & cập nhật trạng thái.\n'
        '- Reporting Service (cổng 8003): Tạo và xem báo cáo đơn hàng / sản phẩm.'
    ),
    'VERSION': '1.0.0',
    'SERVE_INCLUDE_SCHEMA': False,
    'COMPONENT_SPLIT_REQUEST': True,
    'SECURITY': [{'BearerAuth': []}],
    'APPEND_COMPONENTS': {
        'securitySchemes': {
            'BearerAuth': {
                'type': 'http',
                'scheme': 'bearer',
                'bearerFormat': 'JWT',
                'description': 'Nhập token JWT lấy được từ Auth Service (POST http://localhost:8000/login hoặc POST /workflow/login).'
            }
        }
    }
}

# Cấu hình kết nối tới 4 dịch vụ SOA
AUTH_SERVICE_BASE_URL = os.environ.get('AUTH_SERVICE_BASE_URL', 'http://127.0.0.1:8000')
PRODUCT_SERVICE_BASE_URL = os.environ.get('PRODUCT_SERVICE_BASE_URL', 'http://127.0.0.1:8001')
ORDER_SERVICE_BASE_URL = os.environ.get('ORDER_SERVICE_BASE_URL', 'http://127.0.0.1:8002')
REPORT_SERVICE_BASE_URL = os.environ.get('REPORT_SERVICE_BASE_URL', 'http://127.0.0.1:8003')
SOA_REQUEST_TIMEOUT = int(os.environ.get('SOA_REQUEST_TIMEOUT', '5'))
