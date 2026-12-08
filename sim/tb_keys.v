`timescale 1ns/1ps
module tb_keys;
reg clk=0;always #5 clk=~clk;
reg rst_n=0,k0=1,k1=1;wire s0,s1,mode;
integer count0=0,count1=0,countmode=0;
music_keys #(.HOLD_CYCLES(10)) keys(clk,rst_n,k0,k1,s0,s1,mode);
always @(posedge clk)begin if(s0)count0=count0+1;if(s1)count1=count1+1;if(mode)countmode=countmode+1;end
task tick;input integer n;begin repeat(n)@(negedge clk);end endtask
initial begin
 tick(3);rst_n=1;tick(2);k0=0;tick(4);k0=1;tick(3);
 if(count0!=1)$fatal(1,"short KEY0 failed");
 k1=0;tick(3);k1=1;tick(3);if(count1!=1)$fatal(1,"short KEY1 failed");
 k0=0;tick(2);k1=0;tick(30);k0=1;tick(3);k1=1;tick(4);
 if(countmode!=1||count0!=1||count1!=1)$fatal(1,"chord emitted stray short press");
 k0=0;k1=0;tick(3);k0=1;k1=1;tick(4);
 if(countmode!=1||count0!=1||count1!=1)$fatal(1,"short chord not suppressed");
 $display("PASS: single release actions, long chord once, staggered releases, short chord suppression");$finish;
end
endmodule
