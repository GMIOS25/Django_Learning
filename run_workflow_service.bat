@echo off
title Service 5: Sales Workflow & Client Service (Port 8004)
echo ========================================================
echo   KHOI DONG SERVICE 5: WORKFLOW ^& CLIENT (BAI 6 - SOA)
echo   Giao dien Web Client: http://127.0.0.1:8004/
echo   Swagger UI:           http://127.0.0.1:8004/swagger/
echo   Ket noi Auth Service:      http://127.0.0.1:8000
echo   Ket noi Product Service:   http://127.0.0.1:8001
echo   Ket noi Order Service:     http://127.0.0.1:8002
echo   Ket noi Reporting Service: http://127.0.0.1:8003
echo ========================================================

cd /d %~dp0
call .\venv\Scripts\activate.bat
python workflow_service\manage.py runserver 8004
pause
