# Out-of-context synthesis + implementation with reports.
#
#   Tcl console (what the author uses):
#       cd C:/Users/alros/Documents/Projects/FPGA-Project/fpga-pipeline/syn
#       source build.tcl                 ;# ITCH 5.0 design (mdp_itch_top), results in syn/out_itch
#       set TOP mdp_top; source build.tcl  ;# the older ITCH-lite design, results in syn/out
#       set ASYNC_CORE 1; source build.tcl ;# two-clock build: book on clk_core, Gray-coded async FIFOs,
#                                          ;# results in syn/out_itch_async (constraints: syn/cdc.xdc, checked by syn/cdc_check.tcl)
#       set AB 1; set RUN <name>; source build.tcl    ;# two receive lines on clk_a and clk_b, both 6.4 ns (constraints: syn/cdc_ab.xdc, checked by syn/cdc_ab_check.tcl)
#       set CORE_PERIOD 4.0                ;# core clock period for the two-clock build (default 4.0 ns)
#       source build_u50.tcl               ;# second target: Alveo U50, 322.265625 MHz (sets PART, PERIOD and RUN, then sources this file)
#       set PERIOD 4.0 ; set EFFORT high   ;# the 250 MHz build: synthesis at 4.0 ns too, exploring directives (see implement.tcl)
#   Batch:
#       vivado -mode batch -source syn/build.tcl -tclargs <part> <clk_period_ns>
#   e.g.   vivado -mode batch -source syn/build.tcl -tclargs xc7k70tfbg676-2 6.4
#
# Defaults: xc7k70tfbg676-2 (a Kintex-7 that the free Vivado edition supports),
# 6.4 ns (156.25 MHz, the 10G / 64-bit datapath clock).
# Outputs go to syn/out/: timing_summary.rpt, worst_paths.rpt,
# utilization.rpt, utilization_flat.rpt, methodology.rpt, <top>_routed.dcp.

# PART and PERIOD, if set before sourcing, take precedence over the batch arguments
set part   [expr {[info exists PART] ? $PART : [info exists argv] && [llength $argv] > 0 ? [lindex $argv 0] : "xc7k70tfbg676-2"}]
set period [expr {[info exists PERIOD] ? $PERIOD : [info exists argv] && [llength $argv] > 1 ? [lindex $argv 1] : 6.4}]

# which design: set TOP before sourcing (default mdp_itch_top)
if {![info exists TOP]} { set TOP mdp_itch_top }
if {![info exists ASYNC_CORE]} { set ASYNC_CORE 0 }
if {![info exists AB]} { set AB 0 }
if {$AB && $ASYNC_CORE} { error "build.tcl: AB=1 with ASYNC_CORE=1 has no constraints yet" }
if {![info exists CORE_PERIOD]} { set CORE_PERIOD 4.0 }
if {$TOP eq "mdp_top"} {
    set outname out
    set rtl [list mdp_fifo mdp_hdr_parse mdp_msg_asm mdp_book mdp_order_tx mdp_top]
} else {
    set outname [expr {$ASYNC_CORE ? "out_itch_async" : "out_itch"}]
    set rtl [list mdp_fifo mdp_pkt_fifo mdp_sync2 mdp_async_fifo mdp_rst_sync mdp_ptp_rtc mdp_lat_stats mdp_lat_hist \
                  mdp_itch_unit mdp_itch_frame mdp_itch_book mdp_ouch_tx mdp_tx_fifo mdp_rx_cdc mdp_ab_trust mdp_ab_arb mdp_ouch_rx mdp_order_track mdp_itch_top]
}

puts "=== BUILD: TOP=$TOP ASYNC_CORE=$ASYNC_CORE period=$period core_period=$CORE_PERIOD ==="
set root [file normalize [file join [file dirname [info script]] ..]]
# Named run: `set RUN 02-bram-order-table` before sourcing puts everything in syn/runs/<RUN>/ so no run
# overwrites another.  Without RUN the old folders (out_itch, out_itch_async, out) are used.
if {[info exists RUN]} { set outname "runs/$RUN" }
set out  [file join $root syn $outname]
file mkdir $out
# which source version made these results
set commit "unknown"; set dirty "unknown"
catch { set commit [string trim [exec git -C $root rev-parse --short HEAD]] }
catch { if {[string trim [exec git -C $root status --porcelain -- rtl]] eq ""} { set dirty clean } else { set dirty "UNCOMMITTED CHANGES IN rtl/" } }
set fh [open [file join $out info.txt] w]
set runname $outname; if {[info exists RUN]} { set runname $RUN }
puts $fh "run:        $runname"
puts $fh "date:       [clock format [clock seconds] -format {%Y-%m-%d %H:%M}]"
puts $fh "git commit: $commit   (rtl: $dirty)"
puts $fh "top:        $TOP   ASYNC_CORE=$ASYNC_CORE   part=$part   period=$period ns   core_period=$CORE_PERIOD ns   AB=$AB"
close $fh

foreach m $rtl { read_verilog -sv [file join $root rtl ${m}.sv] }

# clock constraint generated from the requested period
set xdc [file join $out clk.xdc]
set fh [open $xdc w]
puts $fh "create_clock -name clk -period $period \[get_ports clk\]"
if {$ASYNC_CORE} {
    puts $fh "create_clock -name clk_core -period $CORE_PERIOD \[get_ports clk_core\]"
}
if {$AB} {
    puts $fh "create_clock -name clk_a -period 6.4 \[get_ports clk_a\]"
    puts $fh "create_clock -name clk_b -period 6.4 \[get_ports clk_b\]"
}
close $fh
read_xdc $xdc

set generics [expr {$ASYNC_CORE ? "-generic ASYNC_CORE=1" : $AB ? "-generic AB=1" : ""}]
synth_design -top $TOP -part $part -mode out_of_context -flatten_hierarchy rebuilt {*}$generics
# after synthesis: the constraints name flops of the netlist.  If one does not exist, `source` stops the build; read_xdc makes a critical warning of it and goes on
# (seen on 2026-12-28), and then only cdc_check.tcl, after routing, notices.
if {$ASYNC_CORE && $TOP eq "mdp_itch_top"} { read_xdc -unmanaged [file join $root syn cdc.xdc] }
if {$AB} { source [file join $root syn cdc_ab.xdc] }
write_checkpoint -force [file join $out ${TOP}_synth.dcp]
report_utilization -file [file join $out utilization_synth.rpt]

source [file join $root syn implement.tcl]
set fh [open [file join $out info.txt] a]
puts $fh "flow:       effort=$EFFORT place=$PLACE_DIRECTIVE margin=$MARGIN ns (place and margin only used with effort=high)"
close $fh

report_timing_summary -max_paths 10 -file [file join $out timing_summary.rpt]
report_timing -max_paths 5 -sort_by slack -path_type full -file [file join $out worst_paths.rpt]
report_utilization -hierarchical -file [file join $out utilization.rpt]
report_utilization -file [file join $out utilization_flat.rpt]
report_methodology -file [file join $out methodology.rpt]
write_checkpoint -force [file join $out ${TOP}_routed.dcp]

set wns [get_property SLACK [get_timing_paths -max_paths 1 -setup]]
puts "RESULT top=$TOP part=$part period_ns=$period WNS_ns=$wns"
if {$ASYNC_CORE && $TOP eq "mdp_itch_top"} {
    foreach c {clk clk_core} {                    ;# the line above only has the worse of the two clocks
        set s [get_property SLACK [get_timing_paths -setup -max_paths 1 -from [get_clocks $c] -to [get_clocks $c]]]
        set h [get_property SLACK [get_timing_paths -hold  -max_paths 1 -from [get_clocks $c] -to [get_clocks $c]]]
        puts "RESULT clock=$c period_ns=[get_property PERIOD [get_clocks $c]] WNS_ns=$s WHS_ns=$h"
    }
    source [file join $root syn cdc_check.tcl]
    puts "RESULT cdc=[expr {$cdc_ok ? {clean} : {NOT CLEAN, see cdc.rpt, bus_skew.rpt and the CDC lines above}}]"
}
if {$AB} {
    foreach c {clk clk_a clk_b} {
        set s [get_property SLACK [get_timing_paths -setup -max_paths 1 -from [get_clocks $c] -to [get_clocks $c]]]
        set h [get_property SLACK [get_timing_paths -hold  -max_paths 1 -from [get_clocks $c] -to [get_clocks $c]]]
        puts "RESULT clock=$c WNS_ns=$s WHS_ns=$h"
    }
    source [file join $root syn cdc_ab_check.tcl]
    puts "RESULT cdc=[expr {$cdc_ok ? {clean} : {NOT CLEAN, see cdc.rpt, bus_skew.rpt and the CDC lines above}}]"
}
# forget the settings so the next build starts from the defaults (a leftover ASYNC_CORE=1 once made a one-clock run a two-clock one)
unset -nocomplain RUN AB ASYNC_CORE CORE_PERIOD TOP PART PERIOD EFFORT MARGIN PLACE_DIRECTIVE
