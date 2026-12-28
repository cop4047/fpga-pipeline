# Clock-domain-crossing constraints for the two-clock build (ASYNC_CORE=1): clk <-> clk_core.
#   Plain Tcl (loops, error checks), so build.tcl reads it after synthesis with  read_xdc -unmanaged.
#   syn/cdc_check.tcl verifies after routing that every crossing is covered by one of these constraints.
#
# There is deliberately NO set_clock_groups and no false path between the clocks.  set_clock_groups takes precedence over
# set_max_delay, so the first version of this file, which had both, left the Gray pointers without any bound.  Vivado times
# paths between two clocks unless told otherwise, so a crossing that nobody listed here now shows up as a timed path.
#
# What crosses, and what each crossing needs (Tw, Tr: period of the clock that sends, receives):
#   Gray pointers     one bit changes per Tw.  Two bits of one pointer must never be seen out of order, so the arrival times of
#                     the bits may differ by less than Tw: set_bus_skew.  The delay itself is bounded too (it is latency).
#                     The sending flops are found by tracing back from the synchroniser, not by name: the top bit of a Gray code equals
#                     the top bit of the binary pointer, Vivado merges the two flops, and a name pattern misses that bit.
#   FIFO data -> order-table address   same path, but into a block RAM, whose contents may be lost if the address moves while the port is
#                     enabled.  The RTL enables it only when a message is accepted (ord_rd_en); cdc_check.tcl looks for that enable.
#   FIFO data         written into LUTRAM by the sender, read asynchronously by the receiver.  Data and Gray pointer leave at the same
#                     edge.  The pointer then needs two synchroniser flops and the registered empty flag, and the word is
#                     captured at the earliest one edge later: at least 3 receiver edges after the first one that can see the
#                     pointer.  2*Tr for the whole path (RAM clock -> read -> logic -> flop) is therefore safe.
#   order word        the same, but into the output register of the FIFO (REG_OUT = 1), which loads it at the edge at which the empty flag falls: one edge earlier, so Tr.
#   risk_kill, risk_exp_clr   independent single bits through mdp_sync2: a bounded delay, no skew limit.
#   rst               asynchronous on purpose, released by mdp_rst_sync in each domain: false path to the PRE pins only.
#   cfg_*, counters   ports without a clock in this out-of-context build, so nothing is timed.  They may only change / be read while
#                     idle.  A design that drives cfg_* from registers has to add its own constraint for them.

proc cdc_cells {pat} {
    set c [get_cells -quiet -hierarchical -filter "NAME =~ $pat && IS_PRIMITIVE"]
    if {[llength $c] == 0} { error "cdc.xdc: no cell matches $pat (renamed in the RTL?), the crossing would be unconstrained" }
    return $c
}

proc cdc_gray {to tw tr} {
    set t [cdc_cells $to]
    set f [all_fanin -flat -startpoints_only -only_cells [get_pins -of_objects $t -filter {REF_PIN_NAME == D}]]
    if {[llength $f] != [llength $t]} { error "cdc.xdc: [llength $t] synchroniser bits at $to but [llength $f] sending flops: logic in the crossing?" }
    set_max_delay -datapath_only -from $f -to $t [expr {min($tw, $tr)}]
    set_bus_skew -from $f -to $t [expr {min($tw, $tr)}]
}

set cdc_tn [get_property PERIOD [get_clocks clk]]
set cdc_tc [get_property PERIOD [get_clocks clk_core]]

# message FIFO: clk -> clk_core
cdc_gray *u_msg_fifo/u_w2r/s1_reg* $cdc_tn $cdc_tc
cdc_gray *u_msg_fifo/u_r2w/s1_reg* $cdc_tc $cdc_tn
set_max_delay -datapath_only -from [cdc_cells *u_msg_fifo/mem_reg*] -to [get_clocks clk_core] [expr {2 * $cdc_tc}]

# order FIFO: clk_core -> clk
cdc_gray *u_ord_fifo/u_w2r/s1_reg* $cdc_tc $cdc_tn
cdc_gray *u_ord_fifo/u_r2w/s1_reg* $cdc_tn $cdc_tc
set_max_delay -datapath_only -from [cdc_cells *u_ord_fifo/mem_reg*] -to [cdc_cells *u_ord_fifo/g_out.out_q_reg*] $cdc_tn

# shares that come back to the exposure: clk -> clk_core
cdc_gray *u_rel_fifo/u_w2r/s1_reg* $cdc_tn $cdc_tc
cdc_gray *u_rel_fifo/u_r2w/s1_reg* $cdc_tc $cdc_tn
set_max_delay -datapath_only -from [cdc_cells *u_rel_fifo/mem_reg*] -to [get_clocks clk_core] [expr {2 * $cdc_tc}]

# live risk controls: clk -> clk_core
set_max_delay -datapath_only -from [get_clocks clk] -to [cdc_cells *u_risk/s1_reg*] $cdc_tc

# reset synchronisers
set_false_path -to [get_pins -of_objects [cdc_cells *g_rst.u_r?/q_reg*] -filter {REF_PIN_NAME == PRE}]
