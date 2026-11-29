// 4S Li-ion pack model (device under test), one 2-RC equivalent circuit per cell.
// Cell resistances are the per-cell values measured in Project 1 from the laptop EC (74/57/84/60 mOhm fast);
// the RC split and the OCV curve follow the Project 1 pack fits. Cell 3's lower capacity is an assumption
// (see README); it reproduces the weak-cell behaviour seen in Project 1.
#pragma once
#include <stdbool.h>

#define PACK_CELLS 4

typedef struct {
    float cap_ah;      // capacity
    float soc;         // 0..1
    float r0, r1, c1;  // ohm, ohm, farad
    float r2, c2;
    float v1, v2;      // RC branch voltages
} cell_t;

typedef struct {
    cell_t c[PACK_CELLS];
    float cutoff_v;    // per-cell protection cutoff (BMS)
    bool tripped;
    int tripped_cell;
} pack_t;

void pack_init(pack_t *p, float soc0);
float cell_ocv(float soc);
float cell_v(const cell_t *c, float i);
float pack_v(const pack_t *p, float i);
// Advance by dt seconds at discharge current i (A, >0 = discharge). Returns pack terminal voltage.
float pack_step(pack_t *p, float i, float dt);
float pack_r_fast_true(const pack_t *p);   // sum of R0 (instant step)
float pack_r_10s_true(const pack_t *p);    // sum of R0 + R1(1-e^-10/t1) + R2(1-e^-10/t2)
