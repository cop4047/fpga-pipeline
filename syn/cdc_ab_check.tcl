# Build with two receive lines: reports on the clock crossings, and a check that none of them is left to chance (the counterpart of cdc_check.tcl).
#   source it with a routed design open and `out` set to the report folder (build.tcl does).  Sets cdc_ok to 1 or 0.
# Passes only if
#   (1) clk_a -> clk, clk -> clk_a, and the same for clk_b, have timed crossings, and every one is a set_max_delay -datapath_only path with slack >= 0,
#   (2) clk_a and clk_b have no path between them,
#   (3) the four pointer buses meet their set_bus_skew,
#   (4) every flop that takes a FIFO word has a clock enable that is driven by logic, and the word goes nowhere else (outputs of the RAM that drive nothing do not count),
#   (5) report_cdc has no Critical and no Warning left after waivers for exactly these pins.
set cdc_ok 1

foreach l {a b} {
    # CDC-15, FIFO word -> output register: the register only loads once the synchronised pointer says that the word is there
    set from [get_pins -hierarchical -filter "NAME =~ *u_rx_$l/u_fifo/mem_reg*/CLK"]
    set to {}
    set bare 0
    set stub 0
    foreach d [all_fanout -flat -endpoints_only $from] {
        if {[get_property CLASS $d] eq "pin" && [get_property DIRECTION $d] eq "OUT" &&
            [llength [get_pins -quiet -leaf -of_objects [get_nets -quiet -of_objects $d] -filter {DIRECTION == IN}]] == 0} { incr stub; continue }
        if {[get_property CLASS $d] ne "pin" || [get_property REF_PIN_NAME $d] ne "D"} { incr bare; continue }
        set ce [get_nets -quiet -of_objects [get_pins -quiet -of_objects [get_cells -of_objects $d] -filter {REF_PIN_NAME == CE}]]
        if {[llength $ce] == 1 && [get_property TYPE $ce] ni {POWER GROUND} && [string match *out_q_reg* $d]} { lappend to $d } else { incr bare }
    }
    puts "CDC line $l word: [llength $to] flops behind a clock enable, $bare other endpoints, $stub RAM outputs that drive nothing"
    if {[llength $to] == 0 || $bare > 0} { set cdc_ok 0 } else {
        create_waiver -type CDC -id CDC-15 -from $from -to $to -description "word is captured only when the synchronised pointer says it is there"
    }
    # CDC-6, several bits through one synchroniser: Gray code whose skew is bounded, checked below
    foreach s {u_w2r u_r2w} {
        set to [get_pins -hierarchical -filter "NAME =~ *u_rx_$l/u_fifo/$s/s1_reg*/D"]
        create_waiver -type CDC -id CDC-6 -from [all_fanin -flat -startpoints_only $to] -to $to -description "Gray code with set_bus_skew"
    }
}

# CDC-26, which Vivado reports for the asynchronous assertion of a reset synchroniser (no LUTRAM is involved): these three pins and no others
set to [get_pins -hierarchical -filter {NAME =~ *g_rst.u_rn/q_reg*/PRE || NAME =~ *g_ab.u_r?/q_reg*/PRE}]
puts "CDC rst: [llength $to] PRE pins of reset synchronisers"
if {[llength $to] != 6} { set cdc_ok 0 }
create_waiver -type CDC -id CDC-26 -from [get_ports rst] -to $to -description "asynchronous assert of mdp_rst_sync, released through two flops"

report_cdc -details -file [file join $out cdc.rpt]
report_clock_interaction -file [file join $out clock_interaction.rpt]
report_exceptions -file [file join $out exceptions.rpt]
report_bus_skew -file [file join $out bus_skew.rpt]
report_waivers -file [file join $out waivers.rpt]

foreach {f t} {clk_a clk clk clk_a clk_b clk clk clk_b} {
    set paths [get_timing_paths -quiet -setup -from [get_clocks $f] -to [get_clocks $t] -max_paths 100000 -nworst 1]
    set open 0
    set worst ""
    foreach p $paths {
        if {![string match -nocase "*datapath*only*" [get_property EXCEPTION $p]]} {
            if {$open < 5} { puts "CDC: no constraint: [get_property STARTPOINT_PIN $p] -> [get_property ENDPOINT_PIN $p]" }
            incr open
        }
        set s [get_property SLACK $p]
        if {$worst eq "" || $s < $worst} { set worst $s }
    }
    puts "CDC $f -> $t: [llength $paths] endpoints, $open without a -datapath_only bound, worst slack $worst ns"
    if {[llength $paths] == 0 || $open > 0 || $worst < 0} { set cdc_ok 0 }
}
foreach {f t} {clk_a clk_b clk_b clk_a} {
    set n [llength [get_timing_paths -quiet -setup -from [get_clocks $f] -to [get_clocks $t] -max_paths 10]]
    if {$n > 0} { puts "CDC: $n paths $f -> $t, there must be none"; set cdc_ok 0 }
}

set fh [open [file join $out cdc.rpt]]
set txt [read $fh]
close $fh
set left [regexp -all -inline -line {^CDC-\d+\s+(?:Critical|Warning)\s+\d+} $txt]
if {![regexp -line {^CDC-\d+\s+\S+\s+\d+} $txt]} { puts "CDC: cannot read cdc.rpt"; set cdc_ok 0 }
set skew_rpt [report_bus_skew -return_string]
set skew  [regexp -all {Slack \(VIOLATED\)} $skew_rpt]
set nskew [regexp -all {Slack \(MET\)} $skew_rpt]
puts "CDC report_cdc: [llength $left] kinds of Critical or Warning crossing without a waiver $left.  Bus skew: $nskew constraints met, $skew violated"
if {[llength $left] > 0 || $skew > 0 || $nskew < 4} { set cdc_ok 0 }
