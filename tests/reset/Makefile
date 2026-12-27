# A short reset on the two-clock build (docs/AUDIT.md, finding 12).  Simulation only: Icarus 12, cocotb 2.  Ryzen 9 8945HX under WSL2, all simulations at the same time: 30 s
#   make            pulses of 1 network clock cycle and longer: nothing may leave afterwards.  And the open bug, pulses of 2 ns and less: green while it is there, red once it is fixed
#   make look       which orders leave after a pulse of 1 ns, and how many in the 600 cycles behind it (room for 50 frames)
# The RTL's own assertions are compiled out except in "assertion", or the first wrong frame would end the run.  Generated files go to build/ (ignored by git).
ROOT  := $(abspath $(CURDIR)/../..)
B     := $(CURDIR)/build
SMALL := TOP=pipeline ASYNC=1 SYM_W=1 ORD_AW=8 COCOTB_TEST_MODULES=test_reset
PARAM := -g2012 -DMDP_CDC_SIM -Pmdp_itch_top.ASYNC_CORE=1 -Pmdp_itch_top.SYM_W=1 -Pmdp_itch_top.ORD_AW=8
export PYTHONPATH := $(CURDIR)
GOOD  := 6400-4000 12800-4000 6400-3000 6400-8000 12800-10000
BUG   := 500-4000 1000-4000 2000-4000
.PHONY: check good bug assertion look clean

check:
	@$(MAKE) --no-print-directory -j 10 good bug assertion

good: $(GOOD:%=run-%)
bug: $(BUG:%=run-%)

$(B)/off/sim.vvp $(B)/on/sim.vvp: $(wildcard $(ROOT)/rtl/*.sv)
	@mkdir -p $(@D)
	@$(MAKE) --no-print-directory -C $(ROOT)/tb_itch $(SMALL) SIM_BUILD=$(@D) COMPILE_ARGS="$(PARAM) $(if $(findstring /off/,$@),-DSYNTHESIS)" $@ > $(@D)/build.log 2>&1 || (tail -20 $(@D)/build.log; false)

# <pulse in ps>-<core clock in ps>
sim = env PULSE_PS=$(1) CORE_PERIOD_PS=$(2) $(4) $(MAKE) --no-print-directory -C $(ROOT)/tb_itch $(SMALL) CORE_PERIOD_PS=$(2) SIM_BUILD=$(B)/$(3) COCOTB_RESULTS_FILE=$(B)/$(5).xml > $(B)/$(5).log 2>&1
word_of = $(word $(2),$(subst -, ,$(1)))

run-%: $(B)/off/sim.vvp
	@$(call sim,$(call word_of,$*,1),$(call word_of,$*,2),off,EXPECT_BUG=$(if $(filter $*,$(BUG)),1,0),$*); r=$$?; grep -o 'RESULT.*' $(B)/$*.log; \
	  grep -q 'TESTS=1 PASS=1 FAIL=0' $(B)/$*.log && [ $$r = 0 ] || { echo "$*: not as expected, see $(B)/$*.log"; exit 1; }

# with the RTL's assertions: one of them has to notice
assertion: $(B)/on/sim.vvp
	@$(call sim,1000,4000,on,EXPECT_BUG=1,on); grep -o 'mdp_itch_top: frame started without an order' $(B)/on.log

look: $(B)/off/sim.vvp
	@$(call sim,1000,4000,off,EXPECT_BUG=1 SHOW=1 WATCH_CYCLES=600,look); grep -o 'RESULT.*' $(B)/look.log

clean:
	rm -rf $(B)
