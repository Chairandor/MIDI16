@echo off
cd /d "%~dp0\.."
where iverilog >nul 2>nul
if errorlevel 1 (
 echo Optional simulation requires Icarus Verilog in PATH. Quartus can still compile fpga\par\main.qpf.
 pause
 exit /b 1
)
iverilog -g2005 -Wall -s touch_music_top -o sim\top.vvp fpga\rtl\*.v
if errorlevel 1 exit /b 1
iverilog -g2012 -s tb_music -o sim\music.vvp fpga\rtl\*.v sim\tb_music.v
if errorlevel 1 exit /b 1
vvp sim\music.vvp
if errorlevel 1 exit /b 1
iverilog -g2012 -s tb_keys -o sim\keys.vvp fpga\rtl\music_keys.v sim\tb_keys.v
if errorlevel 1 exit /b 1
vvp sim\keys.vvp
if errorlevel 1 exit /b 1
iverilog -g2012 -s tb_fifo -o sim\fifo.vvp fpga\rtl\music_packets.v fpga\rtl\uart_tx.v fpga\rtl\uart_rx.v sim\tb_fifo.v
if errorlevel 1 exit /b 1
vvp sim\fifo.vvp
if errorlevel 1 exit /b 1
py -3 -m unittest discover -s sim -v
pause
