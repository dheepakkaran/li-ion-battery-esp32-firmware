#pragma once

// 1 kHz hard-timer control loop in constant-power mode against the pack model; reports period jitter,
// execution time and power-regulation error.
void rt_loop_bench(int seconds, float p_set_w);

// HPPC-style pulse test (discharge-only, shortened rests) on the 4S pack model, simulated faster than real time.
// For each 10 % step: rest, 10 s pulse, rest, discharge 10 % at C/3. The firmware estimates pack resistance from its
// own (quantised, noisy) measurements and compares with the model truth. Logs 1 Hz rows to /sd/HPPC.CSV if mounted.
void hppc_run(void);
