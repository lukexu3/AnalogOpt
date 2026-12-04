# AnalogOpt

A small first-year project exploring how DC bias changes the gain, bandwidth and DC power of an NMOS common-source amplifier, using Python to drive LTspice.

![Bode gain curves for three bias voltages at a drain resistance of 2 kilohms, with the minus-3 dB bandwidth marked on each curve](docs/img/bode_comparison.png)

*Saved LTspice results at VDD = 5 V, RD = 2 kΩ. The blue, orange and green curves use VBIAS = 1.5 V, 2.0 V and 2.5 V, respectively. Circles mark the saved −3 dB bandwidths.*

**What I found**

- Raising VBIAS from 1.5 V to 2.5 V increased low-frequency gain from 0.7 dB (about 1.1×) to 9.6 dB (about 3.0×).
- Bandwidth fell from 52 MHz to about 43 MHz and changed very little between 2.0 V and 2.5 V.
- DC power rose from 0.68 mW to 5.92 mW.

**What I'm still figuring out.** I can see the frequency response change with bias in simulation, but I can't yet fully explain why from the small-signal model. Connecting DC biasing, hand-calculated small-signal models and SPICE results is what I want to learn next. I'd also like to understand why all three curves approach roughly the same gain (around −6 dB) near 1 GHz.

**How this was built.** This is a personal learning project. I designed the question and directed the work. Much of the code was written with AI assistance. No chip fabrication or physical measurement was involved.

**Limitations.** The LEVEL=1 model and assumed capacitors do not establish real-device performance. The project covers one fixed circuit. New simulations require Windows and LTspice.

[Engineering details](docs/engineering_details.md) · For the offline demo, [download the ZIP](https://github.com/lukexu3/AnalogOpt/archive/refs/heads/main.zip), extract it and open `index.html` in desktop Edge.
