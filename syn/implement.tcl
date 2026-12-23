# Place and route the open design.  Sourced by build.tcl and sweep_one.tcl; both use the same two flows.
#   EFFORT normal   the default commands (all runs up to 22)
#   EFFORT high     exploring directives, and place and route against a clock that is MARGIN ns (default 0.100) shorter than asked.
#                   The tools stop optimising as soon as slack reaches 0, so without this a closed design ends at +0.000.
#                   The extra uncertainty is REMOVED before anything is reported: every WNS is against the real period.
if {![info exists EFFORT]} { set EFFORT normal }
if {![info exists MARGIN]} { set MARGIN 0.100 }
if {![info exists PLACE_DIRECTIVE]} { set PLACE_DIRECTIVE Explore }
if {$EFFORT eq "high"} {
    set_clock_uncertainty -setup $MARGIN [get_clocks clk]
    opt_design -directive Explore
    place_design -directive $PLACE_DIRECTIVE
    phys_opt_design -directive AggressiveExplore
    route_design -directive AggressiveExplore -tns_cleanup
    phys_opt_design -directive AggressiveExplore
    set_clock_uncertainty -setup 0 [get_clocks clk]
    if {[get_property USER_UNCERTAINTY [lindex [get_timing_paths -setup -max_paths 1] 0]] > 0} { error "implement.tcl: the extra clock uncertainty is still set" }
} elseif {$EFFORT eq "normal"} {
    opt_design
    place_design
    phys_opt_design
    route_design
} else { error "EFFORT must be normal or high" }
puts "IMPLEMENT effort=$EFFORT [expr {$EFFORT eq {high} ? "place=$PLACE_DIRECTIVE margin=$MARGIN ns (removed again)" : {}}]"
