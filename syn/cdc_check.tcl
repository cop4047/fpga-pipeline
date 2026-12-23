# Two-clock build: reports on the clock crossings, and a check that none of them is left to chance.
#   source it with a design open and `out` set to the report folder (build.tcl does).  Sets cdc_ok to 1 or 0.
# Passes only if (1) both directions really have timed crossings, (2) every one of them is a set_max_delay -datapath_only path
# with slack >= 0, (3) every set_bus_skew is met, (4) the order table has a real read enable, (5) report_cdc has no Critical entry
# apart from the one waived here.
set cdc_ok 1

# CDC-13, FIFO word -> block RAM address: safe because the port is disabled while the word can change (see cdc.xdc).  Waived only if
# the netlist really has that enable: before it existed, the pin was tied to 1.
set ram [get_cells -quiet -hierarchical -filter {NAME =~ *u_book/ord_mem_reg* && REF_NAME =~ RAMB*}]
set en_ok [expr {[llength $ram] > 0}]
foreach c $ram {
    set n [get_nets -quiet -of_objects [get_pins $c/ENBWREN]]
    if {[llength $n] == 0 || [get_property TYPE $n] in {POWER GROUND}} { set en_ok 0 }
}
puts "CDC order table: [llength $ram] block RAMs, read enable [expr {$en_ok ? {driven by logic} : {MISSING}}]"
if {$en_ok} {
    create_waiver -quiet -type CDC -id CDC-13 -from [get_pins -hierarchical -filter {NAME =~ *u_msg_fifo/mem_reg*/CLK}] \
        -to [get_pins -of_objects $ram -filter {REF_PIN_NAME =~ ADDRBWRADDR*}] \
        -description "address is stable whenever the read port is enabled (ord_rd_en in mdp_itch_book)"
} else { set cdc_ok 0 }

report_cdc -details -file [file join $out cdc.rpt]
report_clock_interaction -file [file join $out clock_interaction.rpt]
report_exceptions -file [file join $out exceptions.rpt]
report_bus_skew -file [file join $out bus_skew.rpt]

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
set crit [regexp -all -line {^CDC-\d+\s+Critical} $txt]
if {![regexp -line {^CDC-6\s+Warning\s+\d+} $txt]} { puts "CDC: cannot read cdc.rpt (the pointer buses are not listed)"; set cdc_ok 0 }
set skew [regexp -all {Slack \(VIOLATED\)} [report_bus_skew -return_string]]
set nskew [regexp -all {Slack \(MET\)} [report_bus_skew -return_string]]
puts "CDC report_cdc: $crit kinds of Critical crossing.  Bus skew: $nskew constraints met, $skew violated"
if {$crit > 0 || $skew > 0 || $nskew < 4} { set cdc_ok 0 }
