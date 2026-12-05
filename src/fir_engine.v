`default_nettype none // be annoying

module fir_engine (
    input  wire clk,
    input  wire rst,
    input  wire filter_reset,
    input  wire [3:0] num_taps,
    input  wire [3:0] out_shift,
    input  wire sat_en,
    input  wire pcm_valid,
    output wire pcm_ready,
    output wire dsp_busy,
    output reg sample_done,
    output reg out_valid,
    input  wire out_ready,
    input  wire signed [15:0] pcm_data,
`ifdef ARRAY_COEFF_PORT
    input  wire signed [15:0] coeff [0:7],
`else
    input  wire [127:0] coeff_flat,
`endif
    output reg signed [15:0] out_data
);

`ifndef ARRAY_COEFF_PORT
    wire signed [15:0] coeff [0:7];
    genvar gi;
    generate
        for (gi = 0; gi < 8; gi = gi + 1) begin : unpack_coeff
            assign coeff[gi] = coeff_flat[16*gi +: 16];
        end
    endgenerate
`endif

    localparam [2:0] S_IDLE   = 3'd0; // waiting for new sample or bypass filter, when new sample comes go next
    localparam [2:0] S_LOAD   = 3'd1; // grabbing sample and coefficient, getting ready to multiply
    localparam [2:0] S_MULT   = 3'd2; // bit multiply the coefficient and the value, keep going for the 16 bits
    localparam [2:0] S_ADD_HI = 3'd3; // add results to the running total, if u still have left go to load otherwise scale the output
    localparam [2:0] S_SCALE  = 3'd4; // keep shifting until ur done, and then send the output and go back to waiting for next cycle

    reg [2:0] state;
    reg [15:0] sample_history [0:7]; // 0 is the newest sample
    reg [7:0] history_valid; // if the data that is present is actually the sample history
    reg [2:0] tap_idx; // keeps track of current and the last tap
    reg [2:0] last_tap;
    reg [3:0] shift_remaining; // counter for how many shifts
    reg sat_latched; // if sat was enabled for this sample

    reg [15:0] multiplicand; // current sample being multiplited
    reg [3:0] bit_idx; // how many ties we are multiplying
    reg [18:0] mul_hi; // upper half of the shift and add registr
    // Eight full-precision products can sum to +2^33, requiring 35 bits.
    reg [34:0] fir_acc; // entire accumualtor, actual bits are in the lower 16 bits. 
    
    // The largest product is (−32768)^2 = 2^30, and eight of them sum to 2^33, so a signed value that large needs 35 bits

    wire clear = rst || filter_reset;
    wire pcm_fire = pcm_valid && pcm_ready;

    assign dsp_busy = (state != S_IDLE);
    assign pcm_ready = (state == S_IDLE) && (!out_valid || out_ready) && !clear; // only ready when idle and the output is free or being freed this cycle
    // since we have extra space between samples this way there is no output FIFO and a finished result can never overwrite an unread one

    // Only the validity bits need clearing, Invalid history reads as zero, and bypass samples enter history just like filtered samples.
    // This saves reset logic on 128 flops which is much needed space. 
    // since bypass still keeps the coefficients switching from bypass to filtering immediately uses real past data
    integer i;
    always @(posedge clk) begin
        if (pcm_fire) begin
            sample_history[0] <= pcm_data;
            for (i = 1; i < 8; i = i + 1)
                sample_history[i] <= sample_history[i-1];
        end
    end
    
// THE MULTIPLIER
    
    // During multiplication, {mul_hi, fir_acc[15:0]} is the signed
    // shift-and-add register. Its upper part starts with the old FIR sum's
    // low word, and its lower part starts with the coefficient bits.
    // After 16 shifts it contains sample * coefficient + old_sum[15:0].
    // S_ADD_HI then adds its high word to the saved old_sum[34:16].
    wire add_hi = (state == S_ADD_HI);
    wire mul_bit = !add_hi && fir_acc[0];
    wire subtract = mul_bit && (bit_idx == 4'd15);
    wire [18:0] sample_ext = {{3{multiplicand[15]}}, multiplicand};
    wire [18:0] adder_a = add_hi ? fir_acc[34:16] : mul_hi;
    wire [18:0] adder_b = add_hi ? mul_hi :
                           ((sample_ext & {19{mul_bit}}) ^ {19{subtract}});
    // The extra low bit supplies the two's-complement carry-in when
    // subtracting the coefficient's sign bit. Both phases use one adder.
    wire [18:0] sum;
    wire unused_carry;
    assign {sum, unused_carry} = {adder_a, 1'b1} + {adder_b, subtract};


//END OF THE MULTIPLIER
    
    // A signed value fits in 16 bits iff bits [34:15] are all equal since those are the upper bits
    wire overflow = (|fir_acc[34:15]) && !(&fir_acc[34:15]);
    wire [15:0] clip_value = fir_acc[34] ? 16'h8000 : 16'h7fff;


    // FINITE STATE MACHINE logic
    
    always @(posedge clk) begin
        if (clear) begin
            state         <= S_IDLE;
            history_valid <= 8'd0;
            out_data      <= 16'sd0;
            out_valid     <= 1'b0;
            sample_done   <= 1'b0;
        end else begin
            sample_done <= 1'b0;
            if (out_valid && out_ready)
                out_valid <= 1'b0; // can overide cause bypass and scale can override it and we know its fine cause the dsp only starts if there was not sample

            case (state)
                S_IDLE: begin
                    if (pcm_fire) begin
                        history_valid <= {history_valid[6:0], 1'b1};
                        if (num_taps == 4'd0) begin // if we are bypassing just sent it out
                            out_data    <= pcm_data;
                            out_valid   <= 1'b1;
                            sample_done <= 1'b1;
                        end else begin
                            state <= S_LOAD; // otherwise go to the laod
                        end
                    end
                end

                S_LOAD: state <= S_MULT; // one clock cycle for setup go on to multipluy

                S_MULT: begin
                    if (bit_idx == 4'd15)
                        state <= S_ADD_HI; // stay for 16 cycles and then add hi
                end

                S_ADD_HI: begin
                    if (tap_idx == last_tap)
                        state <= S_SCALE; // if its the last one go on to the scale set up step
                    else
                        state <= S_LOAD; // otherwise go back and grab the next tap
                end

                S_SCALE: begin 
                    if (shift_remaining == 4'd0) begin // if theres no shifting done, output the clipped value or just the lower 16 bits
                        out_data    <= sat_latched && overflow ? clip_value : fir_acc[15:0];
                        out_valid   <= 1'b1;
                        sample_done <= 1'b1;
                        state       <= S_IDLE;
                    end
                end

                default: state <= S_IDLE; // otherwise just go to idle
            endcase
        end
    end

    // Reset the multiply counter with the rpi because its tied to the state machien transitiosn
    always @(posedge clk) begin
        if (clear || state == S_LOAD)
            bit_idx <= 4'd0;
        else if (state == S_MULT)
            bit_idx <= bit_idx + 4'd1;
    end

    // FSM DATA SETUP
    always @(posedge clk) begin
        case (state)
            S_IDLE: begin // setting up al lvalues with initialsied or with 0s
                if (pcm_fire && (num_taps != 4'd0)) begin
                    last_tap        <= num_taps[3] ? 3'd7 : num_taps[2:0] - 3'd1; // clamp values 9 to 15 to eight taps.
                    tap_idx         <= 3'd0;
                    shift_remaining <= out_shift; 
                    sat_latched     <= sat_en;
                    fir_acc         <= 35'd0;
                end
            end

            S_LOAD: begin
                multiplicand  <= history_valid[tap_idx] ? sample_history[tap_idx] : 16'd0; // grabs the current sample at the current tap index
                mul_hi        <= {3'd0, fir_acc[15:0]}; // the old accumulator moves into mul hi
                fir_acc[15:0] <= coeff[tap_idx]; // coefficient is lower half of fir acc
            end

            S_MULT: begin
                mul_hi        <= {sum[18], sum[18:1]}; // This is the 35-bit arithmetic right shift of {mul_hi, fir_acc[15:0]} after the add. 
                // As multiplier bits are consumed from the bottom, product bits enter at the top of the low half.
                // Because mul_hi started as the old low accumulator word, after 16 shifts the register holds sample × coeff + old_sum[15:0]. The old low word is folded in for free.
                fir_acc[15:0] <= {sum[0], fir_acc[15:1]};
            end

            S_ADD_HI: begin
                fir_acc[34:16] <= sum; // old_hi + mul_hi
                tap_idx        <= tap_idx + 3'd1;
            end

            S_SCALE: begin // shift until righgt by each cycle
                if (shift_remaining != 4'd0) begin
                    fir_acc         <= {fir_acc[34], fir_acc[34:1]};
                    shift_remaining <= shift_remaining - 4'd1;
                end
            end

            default: begin end
        endcase
    end
endmodule

`default_nettype wire
