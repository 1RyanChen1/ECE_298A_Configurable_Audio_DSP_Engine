# Architecture Overview
This ASIC project aims as a configurable DSP engine for audio processing. The system consists of an RP2040/RP2350 on the TinyTapeout board (or any other electrically compatible MCU/FPGA SoC) that supplies the clock source for the system and transmits packetized data over an 8-bit DTR interface, and the Audio Pmod from TinyTapeout Store. The receiver reassembles the 16-bit word, and the parser routes PCM samples directly to the DSP engine, configuration packets to the DSP configuration registers, and coefficient writes to a shadow coefficient bank. The active coefficient bank must not be modified during FIR processing. A COMMIT_COEFF command updates the active bank immediately if idle, or creates a pending coefficient update; the shadow coefficient bank is atomically copied into the active bank only after processing of the current sample has completed. The configurable DSP time-multiplexes the operation through a bit-serial 16-bit datapath and forwards the result to a 1-bit sigma-delta TX for Audio Pmod. The host is responsible for PCM sample rate pacing and only submits new PCM samples according to the desired audio sample rate. The ASIC does not implement an independent audio sample-rate scheduler. Backpressure may delay a transfer if the DSP has not completed processing the previous sample. The host must ensure proper setup/hold time requirements as specified in the DTR SDC timing constraints. Target timing closure is at 20 MHz.

## System Block Diagram

<img width="922" height="359" alt="Overview drawio" src="https://github.com/user-attachments/assets/9f94bf34-aa0a-43e7-8f6b-122d78f5ba03" />

Starting on the left side, an external microcontroller sends clock and data streams into the Packet Parser, which decodes and routes incoming payloads into three distinct paths: raw audio samples (pcm_data, pcm_valid), filter weights (coeff), and operational settings (config). 

New filter weights are staged safely in a double-buffered Coefficient Bank (Active + Shadow) for glitch-free updates, while Config & Status Flags supplies runtime parameters like tap count , saturation, and bit-shifting. 

At the core of the design flow, the FIR Engine processes incoming audio using ready/valid handshaking (pcm_ready) and reports its current states (dsp_busy, sample_done) back to the microcontroller. 

Finally, the filtered digital signal is converted by a Sigma-Delta PWM Output stage to drive real-time playback through the tiny tapeout pmod.

## Packet Parser
<img width="1218" height="466" alt="image" src="https://github.com/user-attachments/assets/2556030d-5149-470e-9068-1a0dc35d0355" />

The packet parser receives and directs data for the chip. It uses double transfer rate (DTR) allowing 16 bits of data to be transferred every cycle. When ready and valid are asserted, the Credit and Occupancy block sends the accept signal to the upper byte register. It latches the upper bits on the rising edge and on the falling edge, the data is pushed directly to the 2-entry Flit FIFO. 

Once downstream interfaces are ready, the Dispatch gating block asserts flit_consume to pop a flit from the FIFO.  This signal notifies the Credit & Occupancy block to free up FIFO occupancy for incoming transfers, and tells the Packet FSM to update its payload tracking (such as decrementing remaining in DATA state or advancing coeff_index in COEFF state). The headers/op-code fields are decoded by the FSM to drive the Flit Demux routing the 16-bit payload to the PCM, Coefficient, Config, or Control output registers or asserting the sticky protocol_error flag if a malformed header is detected.

## Packets and Payloads

## Coefficient Bank

<img width="1021" height="681" alt="activeshadwodark drawio" src="https://github.com/user-attachments/assets/54d78a1a-e909-44db-ad25-ae0e54ee0421" />



Incoming coefficients arrive one tap at a time from the packet parser and get written into the shadow bank, which holds up to 8 filter weights without touching the live filter. Each valid write uses the tap index to pick one 16-bit slot in the shadow bank and stores the new weight while the FIR engine keeps right on running.

When a commit control command comes in, it waits until any active coefficient write is done and the FIR engine is no longer busy. If the filter is still mid-calculation, the commit sits pending until that sample finishes, and the top level holds off new PCM samples so nothing gets out of sync.

Once the filter is idle, all 8 weights copy over from the shadow bank into the active bank at once and raise the updated flag. The shadow bank keeps its values instead of clearing or swapping, so a later packet that only updates a few taps still has the rest ready to go.

As the FIR engine steps through its taps, it reads each active weight off the active bank's bus and multiplies it with the matching sample history entry. A global reset wipes both banks back to zero, while a filter reset only clears the FIR's sample history and state and leaves the stored weights alone.


## FIR Engine


<img width="1200" height="482" alt="FIR Engine" src="https://github.com/user-attachments/assets/d9475376-fa7b-4c97-8441-750d6f01a1c0" />

A sample comes in and gets stored in the sample history, which keeps the last 8. Then the FSM works through the taps one at a time. For each tap, tap_idx picks one coefficient and one old sample, and they wait in Current Coefficient and Current Sample.

The multiply happens one bit at a time. The B mux feeds the adder the sample (only when the current coefficient bit is 1), and the A mux feeds it the partial product so far. The sum goes back into the Shift and Add register, which shifts right. After 16 rounds you have one finished product.

Then add_hi flips both muxes, and the adder folds the product's top half into the running total. That finishes one tap. The FSM bumps tap_idx and repeats until the last tap is done.

When all taps are finished, the total is shifted down to the right size and clipped if it's too big. The output mux then sends it out, or passes the raw input straight through if the filter is set to zero taps.







<img width="904" height="129" alt="image" src="https://github.com/user-attachments/assets/b3fc4099-5d4b-4f21-9ad0-32afb65e48ae" />


in this waveform we can see the engine working through one sample with a 3-tap filter, and the signals line up with the flow in the block diagram. At the start the engine is idle (state = 0, dsp_busy low), and out_data is still showing the previous result, 0x1400. 

Once a new sample is accepted, state jumps to 1 (Load), dsp_busy goes high, tap_idx resets to 0, and fir_acc clears to 0 on the same clock edge. From there the FSM repeats the same Load, Mult, Add pattern (state 1, 2, 3) once per tap, and we can see tap_idx count up 0, 1, 2 as each tap finishes. The accumulator reflects that work: fir_acc changes once per tap as each product gets added to the running total. 

After the first tap it's 0x7FC000000 (a negative value), after the second tap it's back to 0, and after the third it settles at 0x002000000, which is the final filter sum. Then state goes to 4 (Scale) for a cycle and back to 0, and that's when out_valid pulses and out_data updates from 0x1400 to 0x0400. That final value is just the sum shifted right by 15 (2²⁵ / 2¹⁵ = 1024), which brings the result back down to the input's scale. 

dsp_busy stays high the whole time and drops when the engine returns to idle, so we can see the full Load, Mult, Add, Scale flow from the diagram happening in real time.

## Audio Output
## Sigma-Delta Pulse Density Modulation

The output module converts a signed 16-bit PCM sample into a one-bit stream using a 1bit sigma-delta modulator. Audio amplitude is represented by the proportion of output bits that are high.

### Accumulator operation

First, the signed sample (x) is mapped to an unsigned value:

unsigned_sample = x + 32768

sum = accumulator + unsigned_sample

audio_out = sum’s carry bit

accumulator = sum’s lower 16 bits, initially 0

average portion of 1's: u/65536

| Signed PCM sample | Average ones density |
| --- | ---: |
| −32768 | 0% |
| −16384 | 25% |
| 0 | 50% |
| +16384 | 75% |
| +32767 | Approximately 100% |

Signed zero produces 50% density because it represents the midpoint of the unsigned output range.


# Pins

# Design Changes

# Testing

A critical part of the verification process of the dsp module's functionality was testing to see if the coefficients would receive the desirable effects on the audio. We could do this by testing a variety of different edge cases with cocotb, verifying using an actual output audio, and also analyse the frequency domain to see if the desired effects ( ex bass boost, treble boost effects). Detailed below are a list of the different edge cases we did, and what that output actually sounds like. 

# Characteristics / Specs


### test_top_bypass_full_path

this test sets the configurable number of taps to 0, and tests by sending extreme ends of pcm values to the filter. In this test, the output audio should sound exactly the same as the input audio because no coefficients or dsp is being applied to the audio. Specifically, it sends 7 different signed 16-bit audio samples covering extreme negative (-32768), zero (0), extreme positive (32767), and other arbitrary values in the middle.


# 2D Overview

<img width="557" height="521" alt="image" src="https://github.com/user-attachments/assets/e90d41ef-db99-4bd4-bddb-03cc2859c0ca" />

