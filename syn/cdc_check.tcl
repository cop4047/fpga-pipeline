# Two-clock build: reports on the clock crossings, and a check that none of them is left to chance.
#   source it with a routed design open and `out` set to the report folder (build.tcl does).  Sets cdc_ok to 1 or 0.
# Passes only if
#   (1) both directions really have timed crossings, and every one of them is a set_max_delay -datapath_only path with slack >= 0,
#   (2) every set_bus_skew is met (six pointer buses),
#   (3) the order table has a real read enable,
#   (4) report_cdc has no Critical and no Warning left after the waivers below.  Each waiver is tied to the pins it is about and is
#       created only if the netlist has the structure that makes the crossing safe, so a new crossing, or an old one that lost its
#       protection, still shows up.
set cdc_ok 1

proc cdc_driven {pins} {                        ;# 1 if there are pins and none of them is tied to a constant or open
    if {[llength $pins] == 0} { return 0 }
    foreach p $pins {
        set n [get_nets -quiet -of_objects $p]
        if {[llength $n] == 0 || [get_property TYPE $n] in {POWER GROUND}} { return 0 }
    }
    return 1
}

# CDC-13, FIFO word -> block RAM address: safe because the port is disabled while the word can change (see cdc.xdc).
# Before that enable existed, the pin was tied to 1.
set ram [get_cells -quiet -hierarchical -filter {NAME =~ *u_book/g_way*ord_mem_reg* && REF_NAME =~ RAMB*}]
set en_ok [cdc_driven [get_pins -quiet -of_objects $ram -filter {REF_PIN_NAME == ENBWREN}]]
puts "CDC order table: [llength $ram] block RAMs, read enable [expr {$en_ok ? {driven by logic} : {MISSING}}]"
if {$en_ok} {
    create_waiver -type CDC -id CDC-13 -from [get_pins -hierarchical -filter {NAME =~ *u_msg_fifo/mem_reg*/CLK}] \
        -to [get_pins -of_objects $ram -filter {REF_PIN_NAME =~ ADDRBWRADDR*}] \
        -description "address is stable whenever the read port is enabled (ord_rd_en in mdp_itch_book)"
} else { set cdc_ok 0 }

# CDC-15, FIFO word -> flop: safe because the flop only takes the word when one is accepted, so the clock enable must be real.
foreach fifo {u_msg_fifo u_ord_fifo u_rel_fifo} {
    set from [get_pins -hierarchical -filter "NAME =~ *$fifo/mem_reg*/CLK"]
    set to {}
    set bare 0
    foreach d [all_fanout -flat -endpoints_only $from] {
        if {[get_property CLASS $d] ne "pin" || [get_property REF_PIN_NAME $d] ne "D"} { continue }
        if {[cdc_driven [get_pins -quiet -of_objects [get_cells -of_objects $d] -filter {REF_PIN_NAME == CE}]]} { lappend to $d } else {
            if {$bare < 5} { puts "CDC: FIFO word into a flop without clock enable: $d" }
            incr bare
        }
    }
    puts "CDC $fifo word: [llength $to] flops behind a clock enable, $bare without"
    if {[llength $to] > 0} {
        create_waiver -type CDC -id CDC-15 -from $from -to $to -description "word is captured only when the synchronised pointer says it is there"
    }
    if {[llength $to] == 0 || $bare > 0} { set cdc_ok 0 }
}

# CDC-6, more than one bit through a synchroniser: safe for a Gray code whose skew is bounded (checked below), and for the
# exposure clears, which are independent single bits.
foreach s {u_msg_fifo/u_w2r u_msg_fifo/u_r2w u_ord_fifo/u_w2r u_ord_fifo/u_r2w u_rel_fifo/u_w2r u_rel_fifo/u_r2w u_risk} {
    set to   [get_pins -hierarchical -filter "NAME =~ *$s/s1_reg*/D"]
    set from [all_fanin -flat -startpoints_only $to]
    create_waiver -type CDC -id CDC-6 -from $from -to $to -description [expr {$s eq "u_risk" ? "independent single bits" : "Gray code with set_bus_skew"}]
}

# CDC-26, reported by Vivado for the asynchronous assertion of the two reset synchronisers (no LUTRAM is involved).
create_waiver -type CDC -id CDC-26 -from [get_ports rst] -to [get_pins -hierarchical -filter {NAME =~ *g_rst.u_r?/q_reg*/PRE}] \
    -description "asynchronous assert of mdp_rst_sync, released through two flops"

report_cdc -details -file [file join $out cdc.rpt]
report_clock_interaction -file [file join $out clock_interaction.rpt]
report_exceptions -file [file join $out exceptions.rpt]
report_bus_skew -file [file join $out bus_skew.rpt]
report_waivers -file [file join $out waivers.rpt]

foreach {f t} {clk clk_core clk_core clk} {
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

set fh [open [file join $out cdc.rpt]]          ;# the summary table exists only with -details
set txt [read $fh]
close $fh
set left [regexp -all -inline -line {^CDC-\d+\s+(?:Critical|Warning)\s+\d+} $txt]
if {![regexp -line {^CDC-3\s+Info\s+\d+} $txt]} { puts "CDC: cannot read cdc.rpt (the single-bit synchronisers are not listed)"; set cdc_ok 0 }
set skew_rpt [report_bus_skew -return_string]
set skew  [regexp -all {Slack \(VIOLATED\)} $skew_rpt]
set nskew [regexp -all {Slack \(MET\)} $skew_rpt]
puts "CDC report_cdc: [llength $left] kinds of Critical or Warning crossing without a waiver $left.  Bus skew: $nskew constraints met, $skew violated"
if {[llength $left] > 0 || $skew > 0 || $nskew < 6} { set cdc_ok 0 }
