# Continue from a routed two-clock design: repeated post-route optimisation of the core clock, best pass kept.
#   vivado -mode batch -source postroute.tcl -tclargs <routed.dcp> <outdir> <margin_ns> ?<margin_ns> ...?
# One pass per margin.  The margin is extra uncertainty on clk_core while the tools work, because they stop at slack 0; it is removed
# before anything is measured, so every WNS is against the real period.  Reports and the crossing check are made on the best pass.
set dcp [lindex $argv 0]
set out [file normalize [lindex $argv 1]]
set margins [lrange $argv 2 end]
set here [file dirname [file normalize [info script]]]
file mkdir $out
open_checkpoint $dcp

proc pr_slack {kind c} { get_property SLACK [get_timing_paths -$kind -max_paths 1 -from [get_clocks $c] -to [get_clocks $c]] }
proc pr_row {tag margin} {
    set u [get_property USER_UNCERTAINTY [get_timing_paths -setup -max_paths 1 -from [get_clocks clk_core] -to [get_clocks clk_core]]]
    if {$u ne "" && $u > 0} { error "postroute.tcl: the extra clock uncertainty is still set" }
    set all [get_property SLACK [get_timing_paths -setup -max_paths 1]]     ;# all paths, the crossings too
    set row "$tag,$margin,$all,[pr_slack setup clk],[pr_slack setup clk_core],[pr_slack hold clk],[pr_slack hold clk_core]"
    puts "POSTROUTE $row"
    puts $::fh $row
    flush $::fh
    return $all
}
set fh [open [file join $out postroute.csv] w]
puts $fh "pass,margin_ns,WNS_all,WNS_clk,WNS_clk_core,WHS_clk,WHS_clk_core"
set best [pr_row start 0]
write_checkpoint -force [file join $out best.dcp]
set n 0
foreach m $margins {
    incr n
    set_clock_uncertainty -setup $m [get_clocks clk_core]
    phys_opt_design -directive AggressiveExplore
    route_design -directive AggressiveExplore -tns_cleanup
    set_clock_uncertainty -setup 0 [get_clocks clk_core]
    set s [pr_row $n $m]
    if {$s > $best} { set best $s; write_checkpoint -force [file join $out best.dcp] }
}
close $fh
close_design
open_checkpoint [file join $out best.dcp]
report_timing_summary -max_paths 10 -file [file join $out timing_summary.rpt]
report_timing -max_paths 5 -sort_by slack -path_type full -file [file join $out worst_paths.rpt]
report_utilization -file [file join $out utilization_flat.rpt]
report_route_status -file [file join $out route_status.rpt]
delete_waivers -quiet -all
source [file join $here cdc_check.tcl]
puts "RESULT WNS_ns=[get_property SLACK [get_timing_paths -setup -max_paths 1]] cdc=[expr {$cdc_ok ? {clean} : {NOT CLEAN}}]"
