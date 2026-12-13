@echo off
echo ========================================================
echo   KHOI DONG DONG THOI CA 5 DICH VU TRONG KIEN TRUC SOA
echo   - Service 1 (Auth):      http://127.0.0.1:8000
echo   - Service 2 (Product):   http://127.0.0.1:8001
echo   - Service 3 (Order):     http://127.0.0.1:8002
echo   - Service 4 (Reporting): http://127.0.0.1:8003
echo   - Service 5 (Workflow):  http://127.0.0.1:8004 (Web Client UI)
echo ========================================================

start "Auth Service (Port 8000)" cmd /k "call run_auth_service.bat"
timeout /t 2 /nobreak >nul
start "Product Service (Port 8001)" cmd /k "call run_product_service.bat"
timeout /t 2 /nobreak >nul
start "Order Service (Port 8002)" cmd /k "call run_order_service.bat"
timeout /t 2 /nobreak >nul
start "Reporting Service (Port 8003)" cmd /k "call run_report_service.bat"
timeout /t 2 /nobreak >nul
start "Workflow & Client Service (Port 8004)" cmd /k "call run_workflow_service.bat"

echo.
echo Ca 5 dich vu da duoc bat trong 5 cua so rieng biet!
echo Mo trinh duyet tai http://127.0.0.1:8004/ de su dung Web Client Bai 6.
