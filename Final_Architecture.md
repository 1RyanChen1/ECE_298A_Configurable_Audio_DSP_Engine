# Architecture Overview
This ASIC project aims as a configurable DSP engine for audio processing. The system consists of an RP2040/RP2350 on the TinyTapeout board (or any other electrically compatible MCU/FPGA SoC) that supplies the clock source for the system and transmits packetized data over an 8-bit DTR interface, and the Audio Pmod from TinyTapeout Store. The receiver reassembles the 16-bit word, and the parser routes PCM samples directly to the DSP engine, configuration packets to the DSP configuration registers, and coefficient writes to a shadow coefficient bank. The active coefficient bank must not be modified during FIR processing. A COMMIT_COEFF command updates the active bank immediately if idle, or creates a pending coefficient update; the shadow coefficient bank is atomically copied into the active bank only after processing of the current sample has completed. The configurable DSP time-multiplexes the operation through a bit-serial 16-bit datapath and forwards the result to a 1-bit sigma-delta TX for Audio Pmod. The host is responsible for PCM sample rate pacing and only submits new PCM samples according to the desired audio sample rate. The ASIC does not implement an independent audio sample-rate scheduler. Backpressure may delay a transfer if the DSP has not completed processing the previous sample. The host must ensure proper setup/hold time requirements as specified in the DTR SDC timing constraints. Target timing closure is at 20 MHz.

## System Block Diagram

<img width="922" height="359" alt="Overview drawio" src="https://github.com/user-attachments/assets/9f94bf34-aa0a-43e7-8f6b-122d78f5ba03" />

### IO

| Group | TinyTapeout Pin | Direction | Signal | Description |
|---|---|---|---|---|
| RX DTR Link | `ui_in[7:0]` | Input | `link[7:0]` | 8-bit DTR data bus from host (upper byte sampled on `posedge clk`, lower byte on `negedge clk`) |
| RX DTR Link | `uio_in[0]` (`uio[0]`) | Input | `valid` | Host indicates a valid logical flit (SDR, sampled on `posedge clk`) |
| RX DTR Link | `uo_out[0]` (`uo[0]`) | Output | `ready` | ASIC can accept the next logical flit |
| Audio TX | `uo_out[7]` (`uo[7]`) | Output | `pmod_out` | 1-bit first-order sigma-delta modulator output to Audio Pmod |
| Status | `uo_out[6]` (`uo[6]`) | Output | `Config_Updated` | Sticky flag indicating a configuration update has been applied |
| Status | `uo_out[5]` (`uo[5]`) | Output | `Coeff_Updated` | Sticky flag indicating a shadow-to-active coefficient bank commit has completed |
| Status | `uo_out[4]` (`uo[4]`) | Output | `Protocol_Error` | Sticky protocol/parser error flag |
| Status | `uo_out[3]` (`uo[3]`) | Output | `Coeff_Pending` | Coefficient-bank commit is pending a safe idle boundary |
| Status | `uo_out[2]` (`uo[2]`) | Output | `Config_Pending` | Configuration update is pending a safe idle boundary |
| Status | `uo_out[1]` (`uo[1]`) | Output | `Busy` | FIR engine is currently processing a sample |
| Reserved | `uio_in[7:1]` (`uio[7:1]`) | Input (Reserved) | — | Reserved for future use (`uio_out = 8'b0`, `uio_oe = 8'b0`) |

All bidirectional `uio` pins are configured as inputs (`uio_oe[7:0] = 8'b0`), while `ui_in[7:0]` is dedicated input and `uo_out[7:0]` is dedicated output.

### Live Status

- `Busy` (`dsp_busy`): asserted while `fir_engine` is outside `S_IDLE` processing a sample.
- `Coeff_Pending` (`coeff_pending`): asserted while a `COMMIT_COEFF` command is waiting for `!dsp_busy`.
- `Config_Pending` (`config_pending`): asserted while a configuration update is waiting for `!dsp_busy`.

### Sticky Status

- `Config_Updated` (`config_updated`): set in `dsp_state_regs` when a configuration update is applied (immediately if idle, or once `config_pending` resolves at an idle boundary).
- `Coeff_Updated` (`coeff_updated`): set in `dsp_state_regs` when `shadow_coeff_bank` is copied into `active_coeff_bank` on `COMMIT_COEFF` (immediately if idle, or once `coeff_pending` resolves at an idle boundary); the shadow bank retains the committed values.
- `Protocol_Error` (`protocol_error`): set in `rx_packet_parser` when an invalid packet header or illegal FSM state is detected.

Sticky status flags remain asserted until a `STATUS_CLEAR` (`ctrl_id = 2'b11`) control command handshake completes (`ctrl_valid && ctrl_ready`), with new error/update events on the same cycle taking priority over clear.

## Module Interface

| Module | File | Responsibility |
|---|---|---|
| `rx_packet_parser` | `packet_parser.v` | Receive the DTR host link, reconstruct 16-bit flits via a 2-entry negedge/posedge FIFO, decode packets, dispatch PCM/config/coefficient/control transactions, and track `protocol_error` |
| `dsp_state_regs` | `dsp_state_regs.v` | Store active/pending configuration, active/shadow coefficient banks, control handshakes, and config/coefficient status flags |
| `fir_engine` | `fir_engine.v` | Process signed 16-bit PCM samples using the active FIR filter configuration and coefficient bank (up to 8 taps, bit-serial shift-and-add MAC) |
| `out_tx` | `output_tx.v` | Convert processed 16-bit signed PCM samples into a 1-bit first-order sigma-delta modulated Audio Pmod output |

Transactional interfaces use a `valid && ready` handshake on `posedge clk`; non-transactional control, configuration, and status interfaces are level or single-cycle pulse signals as noted below.

#### Internal Interfaces

| Interface | Source | Destination | Type | Signals | Purpose |
|---|---|---|---|---|---|
| PCM Input | `rx_packet_parser` (gated in `tt_um_audio_dsp_engine`) | `fir_engine` | Ready/Valid (gated by `block_pcm`) | `pcm_valid` (`fir_pcm_valid`), `pcm_ready` (`fir_pcm_ready`), `pcm_data[15:0]` | Transfer one signed PCM sample to the FIR engine; gated when `config_pending`, `coeff_pending`, `filter_reset`, `cfg_valid`, or `ctrl_valid` is high |
| Config Write | `rx_packet_parser` | `dsp_state_regs` | Ready/Valid | `cfg_valid`, `cfg_ready`, `cfg_num_taps[3:0]`, `cfg_out_shift[3:0]`, `cfg_sat_en` | Transfer a complete DSP configuration update |
| Coefficient Write | `rx_packet_parser` | `dsp_state_regs` | Ready/Valid | `coeff_valid`, `coeff_ready`, `coeff_idx[2:0]`, `coeff_data[15:0]` | Write one 16-bit coefficient into `shadow_coeff_bank` |
| Control | `rx_packet_parser` | `dsp_state_regs` | Ready/Valid | `ctrl_valid`, `ctrl_ready`, `ctrl_id[1:0]` | Dispatch `COMMIT_COEFF` (`01`), `RESET_FILTER` (`10`), or `STATUS_CLEAR` (`11`) |
| Active Config | `dsp_state_regs` | `fir_engine` | Level | `active_num_taps[3:0]` (`num_taps`), `active_out_shift[3:0]` (`out_shift`), `active_sat_en` (`sat_en`) | Provide the currently active DSP configuration |
| Active Coefficients | `dsp_state_regs` | `fir_engine` | Level | `coeff_flat[127:0]` | Provide the 8 active 16-bit signed coefficients (`coeff[i]` at `[16*i +: 16]`) |
| Filter Reset | `dsp_state_regs` | `fir_engine` | Level / Pulse | `filter_reset` | Synchronously clear `fir_engine` sample-history validity and FSM state during an idle cycle |
| Sample Boundary | `fir_engine` | `dsp_state_regs` | 1-cycle Pulse | `sample_done` | Indicates completion of the current PCM sample (wired to top-level interface; unused inside `dsp_state_regs`) |
| DSP Status | `fir_engine` | `dsp_state_regs` / `uo_out[1]` | Level | `dsp_busy` | Indicates that `fir_engine` is processing a sample (`!dsp_busy` defines the safe update boundary) |
| Processed PCM | `fir_engine` | `out_tx` | Ready/Valid (`out_ready` tied high) | `out_valid` (`pcm_valid`), `out_ready` (`pcm_ready`), `out_data[15:0]` (`pcm_data`) | Transfer processed 16-bit signed PCM sample to the sigma-delta audio output block |


## Host Interface

The host communicates with the ASIC over a source-synchronous, 8-bit dual-transfer-rate (DTR) link paired with single-data-rate (SDR) ready/valid flow control.

### Signal & Pin Mapping

| Logical Signal | TinyTapeout Pin | Direction (Device) | Rate | Description |
| :--- | :--- | :--- | :--- | :--- |
| CLK | clk | Input | Clock | System and interface clock (20 MHz nominal, 50 ns period) |
| RST_N | rst_n | Input | Async/Sync | Active-low reset |
| link[7:0] | ui_in[7:0] | Input | DTR | 8-bit dual-edge data bus (upper byte on posedge, lower byte on negedge) |
| Valid | uio_in[0] | Input | SDR | Host indicates a valid 16-bit flit is being presented at the rising edge |
| Ready | uo_out[0] | Output | SDR | Registered device flow-control signal (1 = receiver FIFO has space) |
| Protocol error | uo_out[4] | Output | Static | Asserted when the device detects a DTR protocol error |
| Coefficients committed | uo_out[5] | Output | Static | Asserted once the filter coefficients have been committed |
| Config applied | uo_out[6] | Output | Static | Asserted once the configuration packet has been applied |
| Audio | uo_out[7] | Output | Audio-rate | PDM audio output, drives the Audio Pmod |

Unused bidirectional pins (`uio_in[7:1]`) are ignored by the device, and all `uio_oe` outputs are driven low (`8'b0000_0000`). Unlisted `uo_out` bits are not used by the host.

### Handshake & DTR Transfer Rules

- Flit Assembly: One logical transfer equals one 16-bit flit (`flit[15:0]`):
  - Rising edge (`posedge clk`): `flit[15:8] <- link[7:0]`
  - Falling edge (`negedge clk`): `flit[7:0] <- link[7:0]`
- Acceptance & Atomic Completion: A new 16-bit flit is accepted when `Valid && Ready` are sampled high on `posedge clk`. Once accepted, the host must complete the falling-edge transfer of the lower byte (`flit[7:0]`) on the immediately following `negedge clk`.
- Backpressure & Retry: If `Valid = 1` and `Ready = 0` at `posedge clk`, the flit is not accepted; the host must hold and retry the same logical 16-bit flit on the next rising clock edge.
- Idle Cycles (`Valid = 0`): When `Valid = 0` at `posedge clk`, no transfer occurs and `link[7:0]` is ignored on both clock edges. The host may insert idle cycles (`Valid = 0`) between packets or between flits within a multi-flit packet without triggering a protocol error.
- Handshake Independence: `Valid` must not depend combinationally on `Ready`. `Ready` is registered on `posedge clk` and indicates front-end buffer availability independently of packet contents or link data.

### Reset & Startup Behavior

- While `rst_n = 0`, the receiver resets all internal pointers and holds `Ready = 0`.
- The host holds `rst_n` low for at least 8 clock cycles, releases it, and waits at least 8 clock cycles before sending the first flit.
- Because `Ready` is registered on `posedge clk`, it remains `0` on the first rising clock edge after `rst_n` deasserts and asserts `1` on the following cycle once the receiver is ready to accept data.

### Configuration Sequence

After startup, the host configures the device with the following flits, each sent with the normal Valid/Ready handshake:

1. `COEFF_WRITE` header covering all 8 coefficient entries, followed by 8 coefficient flits (7 filter taps plus one unused entry set to 0).
2. `COMMIT_COEFF`.
3. A configuration flit selecting 7 taps and enabling processing.

The host then waits at least 24 clock cycles and checks that `uo_out[5]` and `uo_out[6]` are both set before streaming audio. If `uo_out[4]` is set at any time, a protocol error has occurred.

### Clocking & Setup/Hold Timing (20 MHz)

At the target 20 MHz system clock (`CLOCK_PERIOD = 50 ns`), the host should center data transitions a quarter-cycle (`T/4 = 12.5 ns`) after each clock edge:

- Upper Byte (`link[7:0]` for `flit[15:8]`): Driven at `37.5 ns` after `posedge clk` (`12.5 ns` after `negedge clk`), providing `12.5 ns` nominal setup and `12.5 ns` nominal hold around the capturing `posedge clk`.
- Lower Byte (`link[7:0]` for `flit[7:0]`): Driven at `12.5 ns` after `posedge clk`, providing `12.5 ns` nominal setup and `12.5 ns` nominal hold around the capturing `negedge clk`.
- Valid (`uio_in[0]`): Driven as an SDR signal at `37.5 ns` after `posedge clk` alongside the upper byte and held stable across the full 50 ns clock period.

### Sample Rate Pacing
The device does not contain an internal audio sample-rate timer. It processes each incoming PCM sample as fast as the bit-serial FIR engine completes it (1 + NUM_TAPS * 34 clock cycles per sample when NUM_TAPS > 0, where each tap takes 17 cycles for multiply and 17 cycles for shift, or 1 cycle in bypass mode). With 7 taps, this is 239 cycles (1 + 7 * 34).

Each sample is sent as two flits: a DATA packet header indicating one PCM sample, then one flit holding the 16-bit signed sample. The upper byte of the sample is carried on the rising edge and the lower byte on the falling edge.

The host is responsible for pacing samples to the audio sample rate. At the reference rate of 48 kHz with a 20 MHz clock, each sample owns 416 or 417 clock cycles (20,000,000 / 48,000 ≈ 416.7). The host alternates slot lengths (such as two 417-cycle slots and one 416-cycle slot per three samples) so the average rate is exact. The host monitors Ready (uo_out[0]) and retries any flit that is not accepted, so the 3-flit receiver buffer (2-entry DTR FIFO plus 1 decode holding register) never overflows.

## Packet Parser
<img width="1845" height="712" alt="image" src="https://github.com/user-attachments/assets/13a5712f-2e05-4438-9780-1a2c786d6072" />

The packet parser receives and directs data for the chip. It uses double transfer rate (DTR) supporting up to 16 bits per clock cycle when valid and ready are asserted. When ready and valid are asserted (accept), the upper byte register latches the upper bits on the rising edge, and on the falling edge, the combined 16-bit word is pushed into the 2-entry Flit FIFO.

When the decode holding register (flit_data) is available, fifo_take pops a flit from the FIFO and notifies the Credit & Occupancy logic (occ) to free up FIFO occupancy for incoming transfers. Once flit_valid is asserted and downstream interfaces are ready, the Dispatch gating block asserts flit_consume to consume the held flit and advance the Packet FSM (such as decrementing remaining in DATA state or advancing coeff_index in COEFF state). The header opcode fields are decoded by the FSM to route header fields or 16-bit payloads to the PCM, Coefficient, Config, or Control output registers, or to assert the sticky protocol_error flag if a malformed header is detected.

### DTR Implementation
<img width="1823" height="692" alt="image" src="https://github.com/user-attachments/assets/62a08afa-54d7-4cd5-a775-d149d2041ccc" />

The receiver ingests one 16-bit logical word (flit) per clock cycle over an 8-bit dual-transfer-rate (DTR) bus while using a credit counter to sustain single-cycle streaming and absorb downstream backpressure.

#### 1. Host Transmission
The Host sends one 16-bit flit per clock cycle across the 8-bit `link[7:0]` data bus alongside a single-data-rate `valid` (`uio_in[0]`) signal:
- Upper byte `[15:8]` is driven onto `link[7:0]` for capture on the rising edge (`posedge clk`).
- Lower byte `[7:0]` is driven onto `link[7:0]` for capture on the falling edge (`negedge clk`).

#### 2. Four-Stage DTR Data Path
1. **Upper Byte Latch (`posedge clk`):** When both `valid` and `ready` are high, the receiver latches the upper byte (`upper[15:8]`) from `link[7:0]` on the rising clock edge.
2. **2-Entry Flit FIFO (`negedge clk`):** On the immediately following falling clock edge, the receiver samples the lower byte from `link[7:0]`, concatenates `{upper, lower}`, and writes the completed 16-bit flit into a 2-entry FIFO.
3. **Decode Register (`posedge clk`):** On a subsequent rising edge, the 16-bit flit is popped from the FIFO and held in `flit_data[15:0]` so it remains stable for decoding.
4. **Packet Decoder:** The decoder inspects `flit_data[15:0]` and consumes the flit once the downstream target module (`fir_engine` or `dsp_state_regs`) is ready to accept it.

#### 3. Credit Counter & Flow Control (`occ[1:0]`)
To avoid wasting a clock cycle waiting for a handshake turnaround, the Credit Counter (`occ[1:0]`) tracks how many accepted flits are occupying (or in flight toward) the 2-entry FIFO on each `posedge clk`:
- **Increment (`+1` on accept):** Increments whenever a new flit is accepted at `posedge clk` (`valid && ready`).
- **Decrement (`-1` on take):** Decrements whenever a flit moves out of the FIFO into the Decode Register.
- **Backpressure (`ready` on `uo_out[0]`):**
  - `occ = 0` or `1`: The FIFO has space, so `ready` stays `1` and the host can stream back-to-back flits every clock cycle.
  - `occ = 2`: Downstream backpressure has stalled the Decode Register and filled both FIFO slots, so `ready` drops to `0` to pause the host until a flit is consumed.
    
### Packet Format

The communication between host and the system is packet based. Each packet is variable-length and can contain up to 16 flits (including the header flit), where `LEN` specifies the number of payload flits following the header. Therefore, total packet size is `LEN + 1` flits, with a maximum packet size of 16 flits / 32 bytes.
The header flit follows this format:

```text
15                  6 5           2 1         0
+--------------------+-------------+-----------+
| Type specific[15:6]| Length[5:2] | Type[1:0] |
+--------------------+-------------+-----------+
```


### Packet Types
| Type | Packet | Description |
|------|--------|-------------|
| `00` | Control | Controls coefficient commit/FIR state machine, e.g. `COMMIT_COEFF`, `RESET_FILTER`, `STATUS_CLEAR`. |
| `01` | Coefficient | Writes FIR coefficients into the shadow coefficient bank. It does not immediately affect the active filter. |
| `10` | Config | Writes persistent DSP configuration, e.g. `NUM_TAPS` and output scaling/saturation options. |
| `11` | Data | Carries PCM audio samples to the DSP datapath. The parser forwards the payload toward the FIR sample input interface. |


### CONTROL Packet

The CONTROL packet is a single-flit packet (`LEN = 0`). The command is encoded in the type-specific header bits.

| Bits | Field | Description |
|---|---|---|
| `[15:8]` | `RESERVED` | Must be transmitted as `0`; ignored by receiver |
| `[7:6]` | `CTRL_ID[1:0]` | Control command |
| `[5:2]` | `LEN` | Must be `0000` |
| `[1:0]` | `TYPE` | Must be `00` |

| `CTRL_ID` | Command | Description |
|---|---|---|
| `00` | `Reserved` | Reserved (rejected by parser with `protocol_error`) |
| `01` | `COMMIT_COEFF` | Atomically copies the shadow coefficient bank into the active coefficient bank (immediately if idle, or after the current sample finishes processing; shadow bank retains the committed values) |
| `10` | `RESET_FILTER` | Synchronously clears FIR sample history validity and FSM state during an idle cycle |
| `11` | `STATUS_CLEAR` | Clears all sticky status flags (`config_updated`, `coeff_updated`, `protocol_error`), unless overridden by a new update/error on the same cycle |


### CONFIG Packet

The CONFIG packet is a single-flit packet (`LEN = 0`). Configuration changes must not affect a sample already being processed. If a CONFIG packet arrives while the DSP is processing a sample, the configuration update is latched (`config_pending`) and becomes effective after the current sample completes.

| Bits | Field | Description |
|---|---|---|
| `[15:12]` | `NUM_TAPS[3:0]` | Number of active FIR taps. `0` = bypass, `1–8` = FIR tap count (values `9–15` are clamped to `8`) |
| `[11:8]` | `OUT_SHIFT[3:0]` | Arithmetic right-shift applied to the FIR accumulator before conversion back to 16-bit PCM |
| `[7]` | `SAT_EN` | Enables signed output saturation |
| `[6]` | `RESERVED` | Must be transmitted as `0`; ignored by receiver |
| `[5:2]` | `LEN` | Must be `0000` |
| `[1:0]` | `TYPE` | Must be `10` |

`NUM_TAPS = 0` bypasses FIR processing.

`NUM_TAPS = 1` performs a single coefficient multiplication and can therefore be used as a gain operation.

`NUM_TAPS = 2–8` performs an N-tap FIR.


### COEFF_WRITE Packet

A COEFF_WRITE packet writes FIR coefficients into the shadow coefficient bank. It does not modify the active coefficient bank.

The packet always contains 8 coefficient payload flits, therefore `LEN = 8`.

| Header Bits | Field | Description |
|---|---|---|
| `[15:14]` | `RESERVED` | Must be transmitted as `0`; ignored by receiver |
| `[13:6]` | `COEFF_WE[7:0]` | Per-coefficient write enable mask |
| `[5:2]` | `LEN` | Must be `1000` (`8`) |
| `[1:0]` | `TYPE` | Must be `01` |

Payload format:

| Payload Flit | Contents |
|---:|---|
| `0` | `COEFF[0]` |
| `1` | `COEFF[1]` |
| `2` | `COEFF[2]` |
| `3` | `COEFF[3]` |
| `4` | `COEFF[4]` |
| `5` | `COEFF[5]` |
| `6` | `COEFF[6]` |
| `7` | `COEFF[7]` |

For each coefficient `i`:

`COEFF_WE[i] = 1` causes payload flit `i` to overwrite `shadow_coeff[i]`.

`COEFF_WE[i] = 0` causes payload flit `i` to be consumed without writing `shadow_coeff[i]`.

Coefficient writes always target the shadow bank. They do not affect the active coefficient bank until a `COMMIT_COEFF` command is processed.

If `coeff_pending = 1`, enabled coefficient payload flits in new `COEFF_WRITE` packets are stalled until the shadow-to-active bank commit has completed (propagating backpressure to link `ready` once the 2-entry receiver FIFO fills).


### DATA Packet

A DATA packet carries signed 16-bit PCM samples.

| Header Bits | Field | Description |
|---|---|---|
| `[15:6]` | `RESERVED` | Must be transmitted as `0`; ignored by receiver |
| `[5:2]` | `LEN` | Number of PCM samples contained in the packet (`1–15`; `0` triggers `protocol_error`) |
| `[1:0]` | `TYPE` | Must be `11` |

Each payload flit contains exactly one signed 16-bit PCM sample.

| Payload Flit | Contents |
|---:|---|
| `0` | Sample 0 |
| `1` | Sample 1 |
| `...` | `...` |
| `LEN-1` | Sample `LEN-1` |

The maximum DATA packet contains 15 PCM samples:

`1 header + 15 payload flits = 16 flits = 32 bytes`.

### Packet Decoding & Payload Routing FSM
The parser FSM (`state`) transitions on `posedge clk` whenever `flit_consume` (`flit_valid && consume_ok`) is asserted:
<img width="987" height="581" alt="image" src="https://github.com/user-attachments/assets/09ba64fb-721b-491b-a53c-0166fc08793b" />
##### State Behavior Summary
State Behavior Summary
- Reset (!rst_n): Initializes state to IDLE, clears all output valid/data registers, and deasserts protocol_error.
- Handshake Release & STATUS_CLEAR Snooping: On each posedge clk, any output *_valid flag whose valid && ready handshake completes is cleared (unless reloaded by a new flit on the same edge). When a STATUS_CLEAR handshake (ctrl_valid && ctrl_ready && ctrl_id == 2'b11) completes, protocol_error is cleared unless a new error occurs on that same cycle.
- IDLE (Header Decode):
  - TYPE_CTRL (2'b00): Validates LEN == 0 and CTRL_ID != 2'b00, then asserts ctrl_valid with ctrl_id and stays in IDLE. Otherwise sets sticky protocol_error.
  - TYPE_CONFIG (2'b10): Validates LEN == 0, latches cfg_num_taps, cfg_out_shift, and cfg_sat_en, asserts cfg_valid, and stays in IDLE. Otherwise sets sticky protocol_error.
  - TYPE_DATA (2'b11): Validates LEN != 0, loads remaining <= LEN, and transitions to DATA. Otherwise sets sticky protocol_error.
  - TYPE_COEFF (2'b01): Validates LEN == 8, captures coeff_mask <= flit_data[13:6], resets coeff_index <= 3'd0, and transitions to COEFF. Otherwise sets sticky protocol_error.
- DATA (PCM Payload Streaming): Each consumed flit drives pcm_data and pcm_valid, decrementing remaining until the final sample (remaining == 1) returns the FSM to IDLE.
- COEFF (Masked Coefficient Write): Steps coeff_index from 0 to 7 across all 8 payload flits; asserts coeff_valid only when coeff_mask[coeff_index] is 1, returning to IDLE after index 7.
- Illegal State Recovery (default): Drains the current flit (consume_ok = 1), returns state to IDLE, and asserts protocol_error.


### Ordering & Hazard Prevention

To prevent race conditions between asynchronous host packet arrival and multi-cycle FIR execution, the design enforces strict ordering and boundary guarantees across modules:

- **Sample vs. State-Update Mutual Exclusion:** `rx_packet_parser` enforces program order between `DATA`, `CONFIG`, and `CONTROL` transactions (`consume_ok` gating), while top-level integration (`tt_um_audio_dsp_engine`) asserts `block_pcm` whenever `config_pending`, `coeff_pending`, `filter_reset`, `cfg_valid`, or `ctrl_valid` is high. This guarantees a new PCM sample never starts on the same rising clock edge as a configuration update, coefficient commit, or filter reset.
- **Shadow Bank Commit Serialization:** `dsp_state_regs` blocks `COMMIT_COEFF` while any coefficient write is in flight (`ctrl_ready = !coeff_pending && !coeff_valid` for `CTRL_COMMIT`) and blocks new coefficient writes while a commit is waiting for the FIR engine to go idle (`coeff_ready = !coeff_pending`).
- **Sticky Flag Set-Dominates-Clear Priority:** If a `STATUS_CLEAR` handshake completes on the exact same rising edge that a configuration update finishes, a coefficient commit completes, or a new `protocol_error` is detected, the newly asserted flag takes priority over the clear.
- **Single-Domain DTR FIFO Credit Tracking:** Although the DTR front end captures the lower byte and writes the 2-entry flit FIFO on `negedge clk`, FIFO occupancy (`occ`) and link `ready` are tracked entirely in the `posedge clk` domain, avoiding cross-edge pointer comparisons.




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




## Audio Testing


### Bypass
[01_input.mp3](https://github.com/user-attachments/files/35560793/01_input.mp3)


### Lowpass
[02_low_pass.mp3](https://github.com/user-attachments/files/35560773/02_low_pass.mp3)

<img width="1500" height="750" alt="fft_low_pass" src="https://github.com/user-attachments/assets/d88453b6-91f3-42fe-824c-684d96598cca" />

### High pass
[03_high_pass.mp3](https://github.com/user-attachments/files/35560775/03_high_pass.mp3)

<img width="1500" height="750" alt="fft_high_pass" src="https://github.com/user-attachments/assets/bc6c8ddc-d6d2-403a-a799-9f448693a553" />


# Characteristics/Specifications
| Characteristic | Specification |
|---|---|
| **Chip clock** | **20 MHz**. |
| **Audio sample rate** | **44.1 or 48 kHz**, paced by the host. At 48 kHz and 20 MHz, the host has about **417 clock cycles per sample**. |
| **FIR processing time** | **146–161 cycles per sample** with all eight taps enabled, depending on the output shift. ~ **7.30–8.05 µs** at 20 MHz. |
| **FIR throughput** | About **124,000 samples/s** at 20 MHz in the worst-case eight-tap setting. ~ about **2.6×** headroom over 48 kHz for the FIR core. |
| **Input and output** | Signed **16-bit PCM** over an **8-bit dual-edge** host interface. The **1-bit PDM** output updates once per chip clock, or **20 Mbit/s** at the target clock. |

# 2D Overview

<img width="557" height="521" alt="image" src="https://github.com/user-attachments/assets/e90d41ef-db99-4bd4-bddb-03cc2859c0ca" />

# Appendix

## STA and Timing Closure

| Frequency | Worst Setup Slack | Worst Hold Slack
|---|---:|---:|
| 25 MHz — initial implementation | −5.4784 ns | +0.4482 ns |
| 20 MHz — revised implementation | +0.3992 ns | +0.2968 ns |

| What changed | Purpose |
| --- | --- |
| Reduced the implementation clock target from **25 MHz to 20 MHz** | Increased the period from 40 to 50 ns, giving more setup time |
| Registered READY and used rising-edge FIFO occupancy credits | Reduced combinational control depth and removed the falling-edge pointer comparison from the FIFO availability path |
| Added two-stage FIR reset release | Removed raw external reset from the FIR accept/enable logic |
| Removed unnecessary resets from payload storage | Reduced reset loading and associated control logic; valid bits protect unused data |
| Added explicit P&R/signoff SDC constraints | Defined clock, host input/output timing, uncertainty and derating |
| Enabled post-routing design/timing repair | Allowed OpenROAD to resize drivers and insert buffers using routing estimates |
| Added an automated [post-route STA sweep script](.github/scripts/post_pnr_timing_sweep.py) | Reused the routed netlist and extracted SPEFs to check nine corners under nominal and ±1, ±2, ±4 and ±8 ns host arrival variations |

Further STA/P&R detail in [PNR_STA.md](./PNR_STA.md)

# Design Changes

## ALU Optimization

### Iteration 1
* **Description of arrays / memory units:** Used an 8x8 combinational multiplier array (~64 AND gates and 56 full/half adders, generating 4 partial products per tap) alongside ~123 adder bit-slices (56 array + 32 `pp_acc` + 35 `fir_acc`), ~33 negate/increment bits, a 35-bit barrel shifter (4 stages, ~140 `mux2` cells), two 35-bit signed saturation comparators, and separate staging registers (`pp_acc`, `mul_reg`, `current_*`).

### Iteration 2 *(Updated / Changed)*
* **Description of arrays / memory units:** Replaced the 8x8 combinational array with a sequential multiplier to reduce gate count, though keeping separate `pp_acc`, `fir_acc`, and shifter/mux structures left utilization above the 2-tile target.

### Iteration 3 *(Updated / Changed)*
* **Description of arrays / memory units:** Consolidated all arithmetic into a single shared 19-bit adder (down from ~123 adder bit-slices) and removed `pp_acc`, `mul_reg`, and `current_*` (a net reduction of 43 flops across `fir_engine`, from 285 down to 242, after adding `multiplicand`, `mul_hi`, and the 8-bit `history_valid` vector). Reused `fir_acc[15:0]` as both the coefficient shift register and low product word while keeping `fir_acc[34:16]` as the saved high word, replaced the 140-mux 35-bit barrel shifter with a 1-bit-per-cycle shift in `S_SCALE`, and reduced saturation checking to a 20-bit reduction.

### Overall Summary (ALU Optimization)

Moving to the shared 19-bit adder and serial register reuse cut utilization from over 100% down to around **88%** on the 2-tile layout (part of the roughly **19%** overall area reduction). To achieve this area reduction, we serialized both the per-tap arithmetic and final output scaling: each tap now runs serially using 1 cycle to load the sample into `multiplicand`, copy the old low word into `mul_hi`, and load the coefficient into `fir_acc[15:0]` (`S_LOAD`), 16 shift-and-add cycles across `{mul_hi, fir_acc[15:0]}` (`S_MULT`, subtracting on the final sign bit to fold accumulation directly into the multiply), and 1 cycle to add `mul_hi` into `fir_acc[34:16]` (`S_ADD_HI`). Replacing the 35-bit barrel shifter with a 1-bit-per-cycle shift in `S_SCALE` brings total sample latency to `(18 * taps) + out_shift + 2` cycles—taking **146 to 161 cycles** for 8 taps (up from ~50 cycles originally, or ~3x slower) and **89 cycles** worst-case for 4 taps. Even with ~3x more cycles per sample, audio rates (44.1 kHz to 48 kHz) only require a **7.1 MHz to 7.7 MHz** clock at 8 taps (or **4.3 MHz** at 4 taps), and shortening the carry chain from 35 bits down to 19 bits (~46% shorter) reduces combinational path depth, leaving plenty of timing headroom if we want to support more "precise," higher-bit taps later.

## Reset Pin Optimization

### Iteration 1
* **Description:** Added synchronous reset gating to all **285 flip-flops** across `fir_engine` (including all 128 bits of `sample_history` and the 35-bit `fir_acc` datapath), creating extra reset-tree and gating logic overhead.

### Iteration 2 *(Updated / Changed)*
* **Description:** Reduced reset-gated flip-flops in `fir_engine` from **285 down to 29** (removing synchronous reset logic from **256 flops**). Added an 8-bit `history_valid` register to replace resetting all 128 `sample_history` bits (invalid entries read as zero), keeping resets only on the FSM state bits, `history_valid` (8 bits), `out_data` (16 bits), and output status flags, while leaving datapath registers (`fir_acc[34:0]`, `multiplicand`, `mul_hi`) unreset since the FSM overwrites them on the next cycle.

### Overall Summary (Reset Pin Optimization)

Dropping resets on those 256 non-essential datapath and history bits and keeping them only on core state/control signals cleared out extra reset/gating overhead and brought utilization into a passable range at **85.514%** (with all 12 precheck tests passing).

### Datapath Comparison Summary

| Metric | Original | Final |
|---|---|---|
| Multiplier | 8x8 combinational array (~64 AND + 56 FA/HA), 4 partial products per tap | Serial shift-and-add, no array |
| Adder bit-slices | ~123 (array 56 + `pp_acc` 32 + `fir_acc` 35), plus ~33 negate/increment bits | 19 (one adder with carry-in) |
| Flops in `fir_engine` | 285 | 242 |
| Flops with reset logic | 285 | 29 |
| Sign handling | Sign-magnitude (two 8-bit negators, one 17-bit negate) | Subtract on the last coefficient bit |
| Output scaling | 35-bit barrel shifter (4 stages, ~140 `mux2`) | 1-bit shift per cycle in `S_SCALE` |
| Saturation check | Two 35-bit signed comparators | 20-bit reduction |
| Cycles per tap | 6 | 18 |


# Testing

A critical part of the verification process of the dsp module's functionality was testing to see if the coefficients would receive the desirable effects on the audio. We could do this by testing a variety of different edge cases with cocotb, verifying using an actual output audio, and also analyse the frequency domain to see if the desired effects ( ex bass boost, treble boost effects). Detailed below are a list of the different edge cases we did, and what that output actually sounds like. 

## `test_top_bypass_full_path`

This test sets the configurable number of taps to 0 and sends extreme PCM values to the filter. The output audio should sound exactly the same as the input audio because no coefficients or DSP are applied. Specifically, it sends 7 different signed 16-bit audio samples covering extreme negative (-32768), zero (0), extreme positive (32767), and other arbitrary values in the middle.

<img width="936" height="175" alt="e8588b87-5c45-4849-b6b9-9e84c9cfd01c" src="https://github.com/user-attachments/assets/f1f8e612-9450-418e-b6e9-6ea9dafc61bf" />

## `test_top_three_tap_signed_fir`

A simple filter design test using preset coefficients to make sure the shift-add logic works for the filter, and that varying filter settings are allowed. The values used were 0.5, 0.25 and 0.25.

An example of the test waveforms for this test can be pictured above. We can follow the process of the DSP engine by looking at the different states the FSM takes. We start with state 0 (idle), when the engine is waiting for a sample to come in. Next, we see it go into state 1, where the engine is loaded with the coefficients and samples. Since this is a 3-tap system, we can see the FIR engine go through the process of multiplication and adding the result to the running total 3 separate times. We then see the engine go through the scaling process 16 times as well. The multiply takes 16 clock cycles, one for each of the 16 bits of the PCM sample.

<img width="936" height="109" alt="cb5f958c-04d7-4d6c-9094-7709ca526830" src="https://github.com/user-attachments/assets/80c33923-891d-4b13-b71e-ec5b618697a2" />


## `test_top_eight_tap_and_saturation`

**Goal:** Tests maximum filter length (8 taps) and overflow clamping (saturation).

**What it does:** Sets all 8 coefficients to `0x4000` ($0.5$), meaning the maximum possible gain is $8 \times 0.5 = 4.0\times$. It feeds six consecutive 16000 samples, which pushes the accumulated sum well past the 16-bit signed ceiling (32767), followed by -16000 and 0s to bring the sum back down.

**Pass criteria:** The output must cleanly clamp at 32767 during overflow (rather than wrapping around to a negative number) and recover accurately once negative/zero samples flush the pipeline.

<img width="2561" height="248" alt="01-surfer-eight-tap-saturation-clear-sharpened" src="https://github.com/user-attachments/assets/8a68bf57-14a4-4089-8e4d-402394798aa4" />


## `test_top_reset_filter_and_config_update`

**Goal:** Verifies that clearing sample history does not wipe programmed coefficients, and that filter settings can be updated mid-stream.

**What it does:**

1. Configures a 2-tap filter ($0.5, 0.5$) and sends two samples (10000, 20000) to populate the delay line.
2. Issues `CTRL_RESET_FILTER` and sends 8000. Because history was wiped to 0, the output should be $0.5(8000) + 0.5(0) = 4000$ (proving coefficients stayed intact while history cleared).
3. Reconfigures the filter down to 1 tap (`NUM_TAPS = 1`) without resending coefficients, sends -12000, and verifies the output is -6000.

<img width="2561" height="231" alt="02-surfer-filter-reset-and-config-sharpened" src="https://github.com/user-attachments/assets/b1dc3050-c9d3-4ddc-bc13-e0506a43b554" />


## `test_top_status_and_control`

**Goal:** Verifies the control-plane handshake, sticky status flags, and status-clearing commands.

**What it does:** Sends a configuration packet and checks that the sticky `CONFIG_UPDATED` pin (`uo_out[6]`) goes high. It then sends `CTRL_CLEAR_STATUS` and checks that the pin drops back to 0. It repeats this sequence for coefficient writes/commits (`COEFF_UPDATED`, `uo_out[5]`).

**Pass criteria:** Sticky status flags latch high upon completion, clear upon command, and leave `PENDING` and `PROTOCOL_ERROR` flags at 0.

<img width="2561" height="326" alt="03-surfer-status-and-control-sharpened" src="https://github.com/user-attachments/assets/a717ab30-88fd-4733-9270-2845e99d374d" />


## `test_top_burst_backpressure_and_order`

**Goal:** Stress-tests the input RX FIFO, packet parser, and flow-control (`READY`) backpressure under a maximum-length burst.

**What it does:** Sets up a 2-tap filter ($0.5, 0.25$) and resets the history. In the full version of this test, it sends a single DATA packet packed with the maximum 15 samples back-to-back. Because the DSP takes multiple clock cycles per sample, the chip will de-assert `READY` to stall the host while its FIFO fills.

**Pass criteria:** Checking the final audio output after all 15 samples finish proves that no samples were dropped during backpressure stalls and that the final two samples remained in the exact right chronological order.

<img width="2561" height="269" alt="04-surfer-burst-backpressure-and-order-sharpened" src="https://github.com/user-attachments/assets/60fe2016-522e-4ea5-9c9f-4ac542ed68ad" />

### The Issue

Distorted, low-quality audio signals came out as output, even with a bypass filter.

### What Caused the Bug

Each PCM sample should represent 20.83 µs because of the 48 kHz sampling rate. The allocated time for 15 samples is therefore 312.5 µs (15 × 20.83 µs).

The problem was that all 15 samples were sent to the chip in a single burst lasting about 0.64 µs. As a result:

- The first 14 PCM samples were allocated only a fractional amount of time in the final output.
- The 15th sample lasted for ~312 µs.

This caused the low-quality output. It sounded as though the sampling rate was being lost, because the output time allocated to the first 14 samples was effectively omitted.

### The Fix

Evenly space out each PCM sample fed into the chip, using its allocated time of 20.83 µs, so that each PCM sample has an evenly distributed time allocation in the output.

### Observations

The Fourier transforms of the working outputs are in sync with the input file within the pass bands. The distorted Fourier transform is never in sync with the input file due to the added noise.

## Test results 

### Distorted Bypass
[asic_bypass_fastfeed.mp3](https://github.com/user-attachments/files/35560717/asic_bypass_fastfeed.mp3)
<img width="1500" height="750" alt="fft_bypass_fastfeed" src="https://github.com/user-attachments/assets/7630bc80-b3cb-4095-a398-79f6f02e171c" />
### Distorted Lowpass
[asic_lowpass_fastfeed.mp3](https://github.com/user-attachments/files/35560729/asic_lowpass_fastfeed.mp3)
<img width="1500" height="750" alt="fft_lowpass_fastfeed" src="https://github.com/user-attachments/assets/bd3064e1-eb38-4c53-9037-7bb8dc730c0d" />


### Distorted Highpass
[asic_highpass_fastfeed.mp3](https://github.com/user-attachments/files/35560761/asic_highpass_fastfeed.mp3)
<img width="1500" height="750" alt="fft_highpass_fastfeed" src="https://github.com/user-attachments/assets/cad45bb3-6eb8-4593-b5a3-23a9a5005e24" />



