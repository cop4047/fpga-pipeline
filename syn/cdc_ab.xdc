# Clock-domain-crossing constraints for two receive lines (AB=1, ASYNC_CORE=0): clk_a -> clk and clk_b -> clk.
#   Plain Tcl, sourced by build.tcl after synthesis, so that an error stops the build.  syn/cdc_ab_check.tcl verifies after routing that every crossing is covered.
# The rules are those of cdc.xdc, and there is no set_clock_groups for the reason given there.
#   Gray pointers   set_max_delay -datapath_only and set_bus_skew, the shorter period
#   FIFO data       LUTRAM written by the line, read into the output register of mdp_async_fifo (REG_OUT = 1).  The pointer needs two synchroniser flops, and the word is loaded
#                   one edge later, at least 2 edges of clk after the first one that can see the pointer.  One period for the whole path is safe
#   rst             asynchronous on purpose: false path to the PRE pins of the reset synchronisers only

proc cdc_cells {pat} {
    set c [get_cells -quiet -hierarchical -filter "NAME =~ $pat && IS_PRIMITIVE"]
    if {[llength $c] == 0} { error "cdc_ab.xdc: no cell matches $pat (renamed in the RTL?), the crossing would be unconstrained" }
    return $c
}

proc cdc_gray {to bound} {
    set t [cdc_cells $to]
    set f [all_fanin -flat -startpoints_only -only_cells [get_pins -of_objects $t -filter {REF_PIN_NAME == D}]]
    if {[llength $f] != [llength $t]} { error "cdc_ab.xdc: [llength $t] synchroniser bits at $to but [llength $f] sending flops: logic in the crossing?" }
    set_max_delay -datapath_only -from $f -to $t $bound
    set_bus_skew -from $f -to $t $bound
}

set cdc_tn [get_property PERIOD [get_clocks clk]]
foreach {cdc_line cdc_clk} {a clk_a b clk_b} {
    set cdc_t [expr {min($cdc_tn, [get_property PERIOD [get_clocks $cdc_clk]])}]
    cdc_gray *u_rx_${cdc_line}/u_fifo/u_w2r/s1_reg* $cdc_t
    cdc_gray *u_rx_${cdc_line}/u_fifo/u_r2w/s1_reg* $cdc_t
    set_max_delay -datapath_only -from [cdc_cells *u_rx_${cdc_line}/u_fifo/mem_reg*] -to [cdc_cells *u_rx_${cdc_line}/u_fifo/g_out.out_q_reg*] $cdc_tn
}
set_false_path -to [get_pins -of_objects [concat [cdc_cells *g_rst.u_rn/q_reg*] [cdc_cells *g_ab.u_ra/q_reg*] [cdc_cells *g_ab.u_rb/q_reg*]] -filter {REF_PIN_NAME == PRE}]
