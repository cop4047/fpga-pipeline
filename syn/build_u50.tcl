# Second target: AMD Alveo U50 (UltraScale+, xcu50-fsvh2104-2-e), 322.265625 MHz.  Same RTL and same flow as the Kintex-7
# build: this file only sets the target and sources build.tcl.
#
#   Tcl console:   cd <repo>/syn ;  source build_u50.tcl            ;# one clock, results in syn/runs/u50-322
#                  set ASYNC_CORE 1 ; source build_u50.tcl          ;# book on clk_core (CORE_PERIOD, default 4.0 ns)
#   Batch:         vivado -mode batch -source syn/build_u50.tcl
#   Dry run of the script on an installed part:   set PART xc7k70tfbg676-2 ; source build_u50.tcl
#
# STATUS: the xcu50 device is NOT installed on the author's machine, so there is no U50 timing or utilisation number.  Install it with
# "Add Design Tools or Devices" (Alveo), then run this file.
#
# The clock: 322.265625 MHz = 10.3125 Gb/s / 32 = 25.78125 Gb/s / 80, a transceiver user clock.  This datapath is 64 bits wide:
#   64 bit x 322.265625 MHz = 20.6 Gb/s:  10G line rate with a factor of two to spare, but NOT 25G line rate.
#   25G with 64 bits needs 390.625 MHz (2.56 ns), or 128 bits at half of that.
#   A 10G MAC with 64 bits delivers its data at 156.25 MHz.  At 322 MHz it needs a clock crossing or a width converter, not in this repo.
# At run time the host has to set  cfg_ptp_inc = 40'h031A6031A6  (3.1030303 ns per clock, 8.32 fixed point).  Histogram bins
# are 4 ns wide, so at this clock two cycle counts can share a bin.
set U50_PERIOD 3.103
if {![info exists PART]} { set PART xcu50-fsvh2104-2-e }
if {[llength [get_parts -quiet $PART]] == 0} {
    error "build_u50.tcl: part $PART is not installed in this Vivado. Add the Alveo / UltraScale+ devices, or set PART to an installed part for a dry run."
}
if {![info exists RUN]} {
    set RUN [expr {[info exists ASYNC_CORE] && $ASYNC_CORE ? "u50-322-async" : "u50-322"}]
    if {![string match xcu50* $PART]} { append RUN "-dryrun-$PART" }     ;# never file another part's numbers under U50
}
set PERIOD $U50_PERIOD
source [file join [file dirname [file normalize [info script]]] build.tcl]
