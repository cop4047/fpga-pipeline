# cocotb testbench for the ITCH 5.0 / MoldUDP64 framer (Icarus Verilog)
#   make                       run the framer tests
#   make TOP=pipeline          run the full-pipeline tests (framer + book + order tx)
#   make TOP=pipeline ASYNC=1 [CORE_PERIOD_PS=4000 CORE_PHASE_PS=1370]
#                              the same tests with an unrelated core clock and Gray-coded async FIFOs
#   make TOP=book              mdp_itch_book alone, one message offered per cycle (hazards, throughput)
#   make TOP=fifo              mdp_async_fifo unit tests (two independent clocks, CDC-aware sim model)
#   make TOP=sfifo             mdp_fifo unit test (one clock)
#   make TOP=pfifo             mdp_pkt_fifo unit tests (words hidden until their packet is good)
#   make TOP=txfifo            mdp_tx_fifo unit tests (a MAC that is not always ready, the kill switch)
#   make TOP=arb               mdp_ab_arb alone, against a Python model in every cycle
#   make TOP=trust             mdp_ab_trust alone: which packets of one line are in doubt, with 4 tags
#   make TOP=rxcdc             mdp_rx_cdc alone: two clocks, frames that do not fit
#   make TOP=ab [ASYNC=1]      the whole pipeline with two receive lines on clocks of their own (AB = 1)
#   make TOP=ouchrx            mdp_ouch_rx alone: the exchange's answers (UFO packets with OUCH 4.2 messages)
#   make TOP=track             mdp_order_track alone, with a ring of 8 orders and 4 stocks
#   make TOP=exec [ASYNC=1]    the whole pipeline with an exchange that answers: position, open shares, exposure
#   make TOP=hist              mdp_lat_hist unit tests (one event per cycle, against a Python histogram)
#   make TOP=pipeline SYM_W=2 ORD_AW=10    another size (4 symbols, 4,096 orders in 1,024 sets); also for TOP=book
#   make TOP=rtc               mdp_ptp_rtc unit tests (cycle-exact against a Python model)
#   make ITCH_SEEDS=1,2,3,4,5,6 ITCH_FRAMES=4000    longer random run
SIM                ?= icarus
SIM_BUILD          ?= sim_build_$(TOP)_a$(ASYNC)
TOPLEVEL_LANG       = verilog
TOP                ?= frame
ASYNC              ?= 0
# size of the design: 2^SYM_W symbols, 2^ORD_AW orders (the Python model reads the same two variables)
SYM_W              ?= 3
ORD_AW             ?= 12
CORE_PERIOD_PS     ?= 4000
CORE_PHASE_PS      ?= 1370
ifeq ($(TOP),pipeline)
COCOTB_TOPLEVEL     = mdp_itch_top
COCOTB_TEST_MODULES = test_pipeline
else ifeq ($(TOP),ab)
COCOTB_TOPLEVEL     = mdp_itch_top
COCOTB_TEST_MODULES = test_ab
else ifeq ($(TOP),arb)
COCOTB_TOPLEVEL     = mdp_ab_arb
COCOTB_TEST_MODULES = test_arb
else ifeq ($(TOP),trust)
COCOTB_TOPLEVEL     = mdp_ab_trust
COCOTB_TEST_MODULES = test_trust
else ifeq ($(TOP),rxcdc)
COCOTB_TOPLEVEL     = mdp_rx_cdc
COCOTB_TEST_MODULES = test_rx_cdc
else ifeq ($(TOP),ouchrx)
COCOTB_TOPLEVEL     = mdp_ouch_rx
COCOTB_TEST_MODULES = test_ouch_rx
else ifeq ($(TOP),track)
COCOTB_TOPLEVEL     = mdp_order_track
COCOTB_TEST_MODULES = test_order_track
else ifeq ($(TOP),exec)
COCOTB_TOPLEVEL     = mdp_itch_top
COCOTB_TEST_MODULES = test_exec
else ifeq ($(TOP),book)
COCOTB_TOPLEVEL     = mdp_itch_book
COCOTB_TEST_MODULES = test_book
else ifeq ($(TOP),fifo)
COCOTB_TOPLEVEL     = mdp_async_fifo
COCOTB_TEST_MODULES = test_async_fifo
else ifeq ($(TOP),sfifo)
COCOTB_TOPLEVEL     = mdp_fifo
COCOTB_TEST_MODULES = test_sync_fifo
else ifeq ($(TOP),pfifo)
COCOTB_TOPLEVEL     = mdp_pkt_fifo
COCOTB_TEST_MODULES = test_pkt_fifo
else ifeq ($(TOP),txfifo)
COCOTB_TOPLEVEL     = mdp_tx_fifo
COCOTB_TEST_MODULES = test_tx_fifo
else ifeq ($(TOP),hist)
COCOTB_TOPLEVEL     = mdp_lat_hist
COCOTB_TEST_MODULES = test_hist
else ifeq ($(TOP),rtc)
COCOTB_TOPLEVEL     = mdp_ptp_rtc
COCOTB_TEST_MODULES = test_rtc
else
COCOTB_TOPLEVEL     = mdp_itch_frame
COCOTB_TEST_MODULES = test_framer
endif
export ASYNC
export SYM_W
export ORD_AW
export CORE_PERIOD_PS
export CORE_PHASE_PS

RTL_DIR = $(abspath $(CURDIR)/../rtl)
VERILOG_SOURCES = $(RTL_DIR)/mdp_itch_unit.sv $(RTL_DIR)/mdp_itch_frame.sv
ifneq ($(filter pipeline ab exec,$(TOP)),)
VERILOG_SOURCES += $(RTL_DIR)/mdp_fifo.sv $(RTL_DIR)/mdp_pkt_fifo.sv $(RTL_DIR)/mdp_itch_book.sv $(RTL_DIR)/mdp_ouch_tx.sv $(RTL_DIR)/mdp_tx_fifo.sv \
                   $(RTL_DIR)/mdp_sync2.sv $(RTL_DIR)/mdp_async_fifo.sv $(RTL_DIR)/mdp_rst_sync.sv \
                   $(RTL_DIR)/mdp_ptp_rtc.sv $(RTL_DIR)/mdp_lat_stats.sv $(RTL_DIR)/mdp_lat_hist.sv \
                   $(RTL_DIR)/mdp_rx_cdc.sv $(RTL_DIR)/mdp_ab_trust.sv $(RTL_DIR)/mdp_ab_arb.sv $(RTL_DIR)/mdp_ouch_rx.sv $(RTL_DIR)/mdp_order_track.sv $(RTL_DIR)/mdp_itch_top.sv
endif
ifeq ($(TOP),book)
VERILOG_SOURCES = $(RTL_DIR)/mdp_itch_book.sv
endif
ifeq ($(TOP),fifo)
VERILOG_SOURCES = $(RTL_DIR)/mdp_sync2.sv $(RTL_DIR)/mdp_async_fifo.sv
endif
ifeq ($(TOP),sfifo)
VERILOG_SOURCES = $(RTL_DIR)/mdp_fifo.sv
endif
ifeq ($(TOP),pfifo)
VERILOG_SOURCES = $(RTL_DIR)/mdp_pkt_fifo.sv
endif
ifeq ($(TOP),txfifo)
VERILOG_SOURCES = $(RTL_DIR)/mdp_fifo.sv $(RTL_DIR)/mdp_tx_fifo.sv
endif
ifeq ($(TOP),hist)
VERILOG_SOURCES = $(RTL_DIR)/mdp_lat_hist.sv
endif
ifeq ($(TOP),arb)
VERILOG_SOURCES = $(RTL_DIR)/mdp_ab_arb.sv
endif
ifeq ($(TOP),trust)
VERILOG_SOURCES = $(RTL_DIR)/mdp_ab_trust.sv
endif
ifeq ($(TOP),rxcdc)
VERILOG_SOURCES = $(RTL_DIR)/mdp_sync2.sv $(RTL_DIR)/mdp_async_fifo.sv $(RTL_DIR)/mdp_rx_cdc.sv
endif
ifeq ($(TOP),ouchrx)
VERILOG_SOURCES = $(RTL_DIR)/mdp_pkt_fifo.sv $(RTL_DIR)/mdp_ouch_rx.sv
endif
ifeq ($(TOP),track)
VERILOG_SOURCES = $(RTL_DIR)/mdp_order_track.sv
endif
ifeq ($(TOP),rtc)
VERILOG_SOURCES = $(RTL_DIR)/mdp_ptp_rtc.sv
endif

ifeq ($(SIM),icarus)
COMPILE_ARGS += -g2012
ifneq ($(filter pipeline ab exec,$(TOP)),)
COMPILE_ARGS += -Pmdp_itch_top.ASYNC_CORE=$(ASYNC) -Pmdp_itch_top.SYM_W=$(SYM_W) -Pmdp_itch_top.ORD_AW=$(ORD_AW)
endif
ifeq ($(TOP),ab)
COMPILE_ARGS += -Pmdp_itch_top.AB=1
endif
ifeq ($(TOP),track)
COMPILE_ARGS += -Pmdp_order_track.SYM_W=2 -Pmdp_order_track.AW=3
endif
ifeq ($(TOP),arb)
COMPILE_ARGS += -Pmdp_ab_arb.W=16 -Pmdp_ab_arb.CMP=15
endif
ifeq ($(TOP),trust)
COMPILE_ARGS += -Pmdp_ab_trust.TAG_W=2
endif
ifeq ($(TOP),book)
COMPILE_ARGS += -Pmdp_itch_book.SYM_W=$(SYM_W) -Pmdp_itch_book.ORD_AW=$(ORD_AW)
endif
# CDC-aware synchroniser model: bits changing inside the sampling aperture resolve at random
ifneq ($(filter 1,$(ASYNC))$(filter ab rxcdc,$(TOP)),)
COMPILE_ARGS += -DMDP_CDC_SIM
endif
ifeq ($(TOP),sfifo)
COMPILE_ARGS += -Pmdp_fifo.W=16 -Pmdp_fifo.AW=3
endif
ifeq ($(TOP),pfifo)
COMPILE_ARGS += -Pmdp_pkt_fifo.W=16 -Pmdp_pkt_fifo.AW=3
endif
ifeq ($(TOP),fifo)
COMPILE_ARGS += -DMDP_CDC_SIM -Pmdp_async_fifo.W=16 -Pmdp_async_fifo.AW=3
endif
endif

export PYTHONPATH := $(CURDIR)/../model:$(PYTHONPATH)

include $(shell cocotb-config --makefiles)/Makefile.sim
