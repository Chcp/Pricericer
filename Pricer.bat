@echo off
rem Pricer launcher for Windows: double-click to open the menu.
rem Needs Python 3.10+ from python.org. Pricer uses only the standard library, so nothing else is installed.
setlocal EnableExtensions EnableDelayedExpansion
chcp 65001 >nul
pushd "%~dp0"
title Pricer

call :find_python
if not defined PY goto :no_python
if not exist "inputs" mkdir "inputs"

:menu
cls
echo  ==========================================================
echo   Pricer - Australian MTG and FaB buy/sell price database
echo  ==========================================================
echo.
echo   1. Full refresh: download card catalogues, import the CSVs
echo      in the inputs folder, match, write the report
echo   2. Search a card across stores
echo   3. Re-match and rewrite the report (no downloads)
echo   4. Save decisions from an edited review queue CSV
echo   5. Open the latest match report
echo   6. Open the reports folder
echo   7. Open the inputs folder (put the store CSVs here)
echo   8. Update store sale prices from the web (takes a while)
echo   0. Exit
echo.
set "CHOICE="
set /p "CHOICE=  Choose 0-8 and press Enter: "
if "!CHOICE!"=="1" goto :refresh
if "!CHOICE!"=="2" goto :search
if "!CHOICE!"=="3" goto :rematch
if "!CHOICE!"=="4" goto :review
if "!CHOICE!"=="5" goto :open_report
if "!CHOICE!"=="6" goto :open_reports
if "!CHOICE!"=="7" goto :open_inputs
if "!CHOICE!"=="8" goto :stores
if "!CHOICE!"=="0" goto :end
goto :menu

:refresh
set "ARGS="
set "FOUND=0"
if exist "inputs\mtgmate_buylist.csv" (
    set "ARGS=!ARGS! --mtgmate inputs\mtgmate_buylist.csv"
    set /a FOUND+=1
    echo   Found inputs\mtgmate_buylist.csv
)
if exist "inputs\gameology_buylist.csv" (
    set "ARGS=!ARGS! --gameology inputs\gameology_buylist.csv"
    set /a FOUND+=1
    echo   Found inputs\gameology_buylist.csv
)
if exist "inputs\goodgames_fab_sell.csv" (
    set "ARGS=!ARGS! --gg-fab inputs\goodgames_fab_sell.csv"
    set /a FOUND+=1
    echo   Found inputs\goodgames_fab_sell.csv
)
if "!FOUND!"=="0" (
    echo.
    echo   No store CSVs found in the inputs folder. Expected any of:
    echo     mtgmate_buylist.csv, gameology_buylist.csv, goodgames_fab_sell.csv
    echo   The catalogues will still be downloaded and matched.
)
echo.
echo   Running. The first run downloads about 55 MB of card data.
echo.
%PY% -m pricer phase1 !ARGS! --out reports
goto :after_report

:rematch
echo.
%PY% -m pricer match
if errorlevel 1 goto :pause_menu
%PY% -m pricer report --out reports
goto :after_report

:after_report
if errorlevel 1 goto :pause_menu
echo.
set "OPEN="
set /p "OPEN=  Open the match report now? (Y/N): "
if /i "!OPEN!"=="Y" goto :open_report
goto :menu

:stores
echo.
%PY% -m pricer update-stores
goto :pause_menu

:search
echo.
set "Q="
set /p "Q=  Card name (or part of it), blank to go back: "
if not defined Q goto :menu
echo.
%PY% -m pricer search !Q!
echo.
goto :search

:review
echo.
echo   Edit the decision_sku_id column of a review_queue CSV in the reports folder,
echo   save it, then give its file name here.
set "F="
set /p "F=  File (blank = newest review queue): "
if not defined F (
    for /f "delims=" %%G in ('dir /b /o-d "reports\review_queue_*.csv" 2^>nul') do (
        set "F=reports\%%G"
        goto :review_run
    )
    echo   No review queue found in the reports folder.
    goto :pause_menu
)
:review_run
%PY% -m pricer review-import "!F!"
goto :pause_menu

:open_report
set "LATEST="
for /f "delims=" %%G in ('dir /b /o-d "reports\match_report_*.md" 2^>nul') do (
    set "LATEST=%%G"
    goto :open_report_go
)
echo.
echo   No report yet. Run option 1 first.
goto :pause_menu
:open_report_go
start "" notepad "reports\!LATEST!"
goto :menu

:open_reports
if not exist "reports" mkdir "reports"
start "" explorer "reports"
goto :menu

:open_inputs
start "" explorer "inputs"
goto :menu

:pause_menu
echo.
pause
goto :menu

:find_python
set "PY="
py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>nul
if not errorlevel 1 (
    set "PY=py -3"
    goto :eof
)
python -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>nul
if not errorlevel 1 set "PY=python"
goto :eof

:no_python
echo.
echo   Python 3.10 or newer was not found.
echo   Install it from https://www.python.org/downloads/windows/
echo   and tick "Add python.exe to PATH" during setup, then run Pricer.bat again.
echo.
start "" "https://www.python.org/downloads/windows/"
pause
goto :end

:end
popd
endlocal
