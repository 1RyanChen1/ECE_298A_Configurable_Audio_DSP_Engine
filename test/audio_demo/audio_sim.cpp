#include "Vaudio_probe.h"

#include <algorithm>
#include <array>
#include <cstdint>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <string>

constexpr int64_t clock_hz = 25'000'000;
constexpr int64_t sample_rate = 24'000;

struct Tick {
    bool ready;
    bool audio;
};

class Simulator {
    Vaudio_probe chip;
    int64_t cycles = 0;

    Tick tick(uint8_t high = 0, uint8_t low = 0, bool valid = false) {
        chip.link = high;
        chip.valid = valid;
        chip.eval();
        bool ready = chip.status & 1;

        chip.clk = 1;
        chip.eval();
        bool audio = chip.status & 0x80;
        if (chip.status & 0x10) throw std::runtime_error("DTR protocol error");

        chip.link = low;
        chip.eval();
        chip.clk = 0;
        chip.eval();
        ++cycles;
        return {ready, audio};
    }

    void send(uint16_t flit) {
        for (int retries = 0; retries < 32; ++retries)
            if (tick(flit >> 8, flit & 0xff, true).ready) return;
        throw std::runtime_error("DTR READY timeout");
    }

public:
    explicit Simulator(const std::array<int16_t, 7>& coefficients) {
        chip.clk = 0;
        chip.rst_n = 0;
        for (int i = 0; i < 8; ++i) tick();
        chip.rst_n = 1;
        for (int i = 0; i < 8; ++i) tick();
        send((0xff << 6) | (8 << 2) | 1);  // COEFF_WRITE, all 8 entries
        for (auto coeff : coefficients) send(static_cast<uint16_t>(coeff));
        send(0);  // Eighth coefficient is unused by the seven-tap filter.
        send(1 << 6);  // COMMIT_COEFF
        send((7 << 12) | (15 << 8) | (1 << 7) | 2);
        for (int i = 0; i < 24; ++i) tick();
        if ((chip.status & 0x60) != 0x60)
            throw std::runtime_error("coefficients or config failed to commit");
        cycles = 0;
    }

    void process(std::istream& source, std::ostream& output) {
        int64_t index = 0;
        int longest_latency = 0;
        uint8_t bytes[2];
        while (source.read(reinterpret_cast<char*>(bytes), 2)) {
            const int64_t start = cycles;
            const int64_t end = (++index * clock_hz) / sample_rate;
            send((1 << 2) | 3);  // DATA packet with one PCM sample
            send(static_cast<uint16_t>((bytes[1] << 8) | bytes[0]));
            while (!chip.pcm_valid) {
                if (cycles - start >= 250) throw std::runtime_error("FIR timeout");
                tick();
            }
            longest_latency = std::max(longest_latency, static_cast<int>(cycles - start));
            const int pcm = static_cast<int16_t>(chip.pcm);
            tick();  // TX latches PCM. Its next clock emits the first PDM bit for this sample.

            int ones = 0;
            int clocks = 0;
            while (cycles < end) {
                if (chip.pcm_valid) throw std::runtime_error("extra PCM output");
                ones += tick().audio;
                ++clocks;
            }
            if (clocks < 700) throw std::runtime_error("sample deadline missed");
            output << pcm << ',' << ones << ',' << clocks << '\n';
        }
        if (!source.eof() || source.gcount() != 0) throw std::runtime_error("invalid PCM input");
        std::cout << index << " samples, longest DTR-to-PCM latency "
                  << longest_latency << " cycles" << std::endl;
    }
};

int main(int argc, char** argv) {
    try {
        if (argc != 4) throw std::runtime_error("usage: simulator low|high input.pcm output.csv");
        constexpr std::array<int16_t, 7> low{512, 3072, 7680, 10240, 7680, 3072, 512};
        auto coeffs = low;
        const std::string mode(argv[1]);
        if (mode == "high") {
            for (auto& coefficient : coeffs) coefficient = -coefficient;
            coeffs[3] += 32768;
        } else if (mode != "low") {
            throw std::runtime_error("unknown filter mode");
        }
        std::ifstream source(argv[2], std::ios::binary);
        std::ofstream output(argv[3]);
        if (!source || !output) throw std::runtime_error("could not open input or output");
        Simulator simulator(coeffs);
        simulator.process(source, output);
        output.flush();
        if (!output) throw std::runtime_error("could not write results");
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
