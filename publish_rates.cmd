@echo off
setlocal EnableExtensions
title GP-FET - Publish Freight Rates

REM ============================================================
REM  ONE-CLICK: rebuild the rate data from the Excel files in this
REM  folder, then upload it to https://github.com/drw00d/GP-FET
REM
REM  This copy lives in the GP-FET repo so the rate check stays with
REM  the file it guards. The work PC runs the copy in the FREIGHT TOOL
REM  folder. Keep that copy in step with this one. If the PC script has
REM  newer steps, keep those steps and do not remove the RATE CHECK block.
REM
REM  Before running: drop the NEW rate files into this folder
REM  (replace the old ones), then double-click this file:
REM    - GP Rail Freight.xlsx       (rail)
REM    - FR00 Gen 2.xlsx            (standard truck)
REM    - Intra Canada BT*.xlsx      (B-Train; the date in the name is fine,
REM                                  it's auto-detected as long as it starts
REM                                  with "Intra Canada BT")
REM
REM  Step 1 also refreshes the DOE diesel fuel price from EIA (truck fuel =
REM  (DOE - $1.25) / 6 mpg per mile). If EIA can't be reached it reuses the
REM  last good value in fuel_doe.json - edit that file ("override": true) to
REM  force a price. See fuel_doe.py.
REM
REM  Note: the web tool loads the COMPRESSED file (rates.json.gz, ~2-3 MB).
REM  The raw rates.json stays local only - it's too big to host.
REM ============================================================

REM Anchor to this script's own folder (the FREIGHT TOOL folder)
cd /d "%~dp0"

set "PUBLISH=%USERPROFILE%\GP-FET-publish"

echo ============================================================
echo   GP-FET : Rebuild ^& Publish Freight Rates
echo ============================================================
echo.

echo [1/5] Rebuilding rate data from the Excel files (+ DOE diesel fuel price)...
python build_rates.py
if errorlevel 1 (
  echo.
  echo  *** BUILD FAILED - see the error above. Nothing was uploaded. ***
  echo.
  pause
  exit /b 1
)

if not exist "%PUBLISH%\.git" (
  echo.
  echo  *** Publish folder not found at "%PUBLISH%".            ***
  echo  *** Setup may be incomplete - nothing was uploaded.     ***
  echo.
  pause
  exit /b 1
)

echo.
echo [2/5] Getting the latest version from GitHub...
git -C "%PUBLISH%" pull --rebase --quiet
if errorlevel 1 (
  echo.
  echo  *** Could not sync with GitHub ^(network?^). Nothing uploaded. ***
  echo.
  pause
  exit /b 1
)

echo [3/5] Copying the new rates.json.gz into the publish folder...
copy /Y "%~dp0rates.json.gz" "%PUBLISH%\rates.json.gz" >nul
if errorlevel 1 (
  echo.
  echo  *** Copy failed. Nothing was uploaded. ***
  echo.
  pause
  exit /b 1
)

REM --- RATE CHECK (do not remove) ---------------------------------
REM Runs after the new file is copied and before git add / commit / push.
REM A failure puts rates.json.gz back and does not upload.
echo.
echo [4/5] Checking the new rates against the last published file...
python "%PUBLISH%\scripts\check_rates.py" --candidate "%PUBLISH%\rates.json.gz" --baseline-ref "@{u}"
if errorlevel 1 (
  git -C "%PUBLISH%" checkout -- rates.json.gz
  echo.
  echo  *** RATE CHECK FAILED. Nothing was uploaded. ***
  echo  rates.json.gz was put back to the last published file.
  echo  See the messages above.
  echo  Thresholds: scripts\rate_check_config.json
  echo  Golden lanes: scripts\golden_lanes.json
  echo.
  pause
  exit /b 1
)
REM --- END RATE CHECK ---------------------------------------------

echo [5/5] Uploading to GitHub...
REM Retire the old raw rates.json from the repo if it's still tracked (too big to host).
git -C "%PUBLISH%" rm --quiet --ignore-unmatch rates.json
git -C "%PUBLISH%" add -- rates.json.gz scripts/golden_lanes.json scripts/rate_check_config.json
if errorlevel 1 (
  echo.
  echo  *** Could not stage the rate files. Nothing was uploaded. ***
  echo.
  pause
  exit /b 1
)
git -C "%PUBLISH%" diff --cached --quiet
if not errorlevel 1 (
  git -C "%PUBLISH%" merge-base --is-ancestor HEAD "@{u}" >nul 2>&1
  if not errorlevel 1 (
    echo.
    echo  rates.json.gz is identical to what is already live - nothing to upload.
    echo  ^(Did you drop in the NEW Excel files first?^)
    echo.
    pause
    exit /b 0
  )
  echo  Retrying upload of previously committed rates...
) else (
  git -C "%PUBLISH%" commit -m "Update rates.json.gz %DATE% %TIME%" --quiet
  if errorlevel 1 (
    echo.
    echo  *** COMMIT FAILED - see the error above. Nothing was uploaded. ***
    echo.
    pause
    exit /b 1
  )
)

git -C "%PUBLISH%" push
if errorlevel 1 (
  echo.
  echo  *** UPLOAD FAILED - see the error above.                      ***
  echo  *** If a browser opened asking you to log in to GitHub,       ***
  echo  *** finish logging in and then run this file again.           ***
  echo.
  pause
  exit /b 1
)

echo.
echo ============================================================
echo   SUCCESS - the live tool is now updated.
echo   ^(The site can take a minute to refresh - hard-refresh Ctrl+F5.^)
echo ============================================================
echo.
pause
