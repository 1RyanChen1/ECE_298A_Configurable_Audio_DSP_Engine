`default_nettype none

// Simulation only: expose the FIR output without changing production RTL.
module audio_probe (
    input wire clk,
    input wire rst_n,
    input wire [7:0] link,
    input wire valid,
    output wire [7:0] status,
    output wire [15:0] pcm,
    output wire pcm_valid
);
    wire [7:0] unused_uio_out;
    wire [7:0] unused_uio_oe;
    tt_um_audio_dsp_engine dut (
        .ui_in(link),
        .uo_out(status),
        .uio_in({7'b0, valid}),
        .uio_out(unused_uio_out),
        .uio_oe(unused_uio_oe),
        .ena(1'b1),
        .clk(clk),
        .rst_n(rst_n)
    );
    assign pcm = dut.out_data;
    assign pcm_valid = dut.out_valid;
endmodule

`default_nettype wire
