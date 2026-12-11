@echo off
chcp 65001 >nul
setlocal EnableExtensions
title ResilientDisk - 幽灵盘符一键修复

echo ============================================================
echo  ResilientDisk 幽灵盘符一键修复
echo  适用：设备已插好、设备管理器能看到，但 Windows 不分配盘符
echo ============================================================
echo.

rem 需要管理员权限（mountvol /R 与 diskpart 都需要）
net session >nul 2>&1
if errorlevel 1 (
    echo [错误] 需要管理员权限。
    echo        请右键 fix_drive_letter.bat -^> “以管理员身份运行”。
    echo.
    pause
    exit /b 1
)

echo 该操作只清理 Windows 的卷挂载点与自动挂载缓存，
echo 不会格式化磁盘、不会写入或修复源设备数据。
echo.

echo [1/2] 清理失效的卷挂载点（mountvol /R）...
mountvol /R >nul 2>&1
echo       完成（返回码 %errorlevel%；非 0 不影响后续步骤）。
echo.

echo [2/2] 清理自动挂载缓存（diskpart automount scrub）...
rem 四条 echo 必须用括号整体送入管道；否则只有最后一条会进入 diskpart。
(echo automount disable & echo automount scrub & echo automount enable & echo exit) | diskpart >nul 2>&1
echo       完成（返回码 %errorlevel%）。
echo.

echo ============================================================
echo  清理完成，请拔下设备重新插入。如果依然没盘符，请去设备管理器显示隐藏设备并卸载灰色项。
echo.
echo    操作路径：Win+X -^> 设备管理器 -^> 查看 -^> 显示隐藏的设备
echo    右键灰色（半透明）的“磁盘驱动器 / 便携设备”项 -^> 卸载设备，
echo    然后拔下设备、重新插入。
echo ============================================================
echo.
pause
endlocal
