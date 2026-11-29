#include "hppc.h"

#include <math.h>
#include <stdint.h>
#include <stdio.h>

#include "driver/gptimer.h"
#include "esp_random.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "pack.h"
#include "selftest.h"

// ------------------------------------------------ measurement + actuator models (INA226-class monitor, 12-bit DAC)
#define V_LSB 0.00125f     // bus voltage LSB
#define I_LSB 0.000025f    // 2.5 uV / 0.1 ohm shunt
#define DAC_FS 3.3f        // full scale = 3.3 A after the 10:1 divider and 0.1 ohm shunt
#define DAC_BITS 12
#define I_MAX 3.0f
#define P_MAX 50.0f
#define UVP_V 12.0f        // e-load under-voltage stop (3.0 V per cell average)

// Measurement noise. v0.1 drew it from esp_random() (hardware RNG): 8 calls per 1 kHz tick cost ~170 us because the
// RNG throttles reads when the radio is off. A seeded xorshift32 is enough for simulated sensor noise.
static uint32_t s_rng = 0x9E3779B9u;
static inline uint32_t xs32(void) {
    s_rng ^= s_rng << 13;
    s_rng ^= s_rng >> 17;
    s_rng ^= s_rng << 5;
    return s_rng;
}
static float noise(float sigma) {   // ~gaussian: sum of 4 uniforms
    float s = 0;
    for (int k = 0; k < 4; k++) s += (float)xs32() * (1.0f / 4294967296.0f) - 0.5f;
    return s * sigma * 1.732f;
}
static float quant(float x, float lsb) { return lsb * roundf(x / lsb); }
static float meas_v(float v) { return quant(v + noise(0.002f), V_LSB); }
static float meas_i(float i) { return quant(i + noise(0.001f), I_LSB); }
static float dac_out(float iset) {   // setpoint -> current actually sunk (analog loop settles in ~15 us << 1 ms)
    if (iset < 0) iset = 0;
    if (iset > I_MAX) iset = I_MAX;
    float lsb = DAC_FS / (1 << DAC_BITS);
    return quant(iset, lsb) * 0.998f + 0.0005f;   // 0.2 % gain error, 0.5 mA offset (after calibration)
}

// ------------------------------------------------ 1 kHz loop benchmark
static TaskHandle_t s_task;
static bool IRAM_ATTR on_alarm(gptimer_handle_t t, const gptimer_alarm_event_data_t *e, void *ctx) {
    BaseType_t hp = pdFALSE;
    vTaskNotifyGiveFromISR(s_task, &hp);
    return hp == pdTRUE;
}

void rt_loop_bench(int seconds, float p_set_w) {
    static pack_t pk;
    pack_init(&pk, 0.60f);
    s_task = xTaskGetCurrentTaskHandle();
    gptimer_handle_t tm;
    gptimer_config_t tc = {.clk_src = GPTIMER_CLK_SRC_DEFAULT, .direction = GPTIMER_COUNT_UP, .resolution_hz = 1000000};
    gptimer_new_timer(&tc, &tm);
    gptimer_event_callbacks_t cb = {.on_alarm = on_alarm};
    gptimer_register_event_callbacks(tm, &cb, NULL);
    gptimer_alarm_config_t ac = {.alarm_count = 1000, .reload_count = 0, .flags.auto_reload_on_alarm = true};
    gptimer_set_alarm_action(tm, &ac);
    gptimer_enable(tm);
    gptimer_start(tm);

    const int n = seconds * 1000;
    float i_set = 0, v_m = pack_v(&pk, 0), integ = 0;
    int64_t last = 0;
    double per_sum = 0, per_sq = 0, p_err_sq = 0;
    int64_t per_min = 1 << 30, per_max = 0, ex_max = 0;
    double ex_sum = 0;
    int cnt = 0, settle_skip = 200;
    for (int k = 0; k < n; k++) {
        ulTaskNotifyTake(pdTRUE, portMAX_DELAY);
        int64_t t0 = esp_timer_get_time();
        // plant: current from the previous setpoint for 1 ms
        float i_act = dac_out(i_set);
        float v = pack_step(&pk, i_act, 0.001f);
        v_m = meas_v(v);
        float i_m = meas_i(i_act);
        // constant power: feed-forward P/V plus integral trim on the measured power error
        float p_m = v_m * i_m;
        integ += 0.002f * (p_set_w - p_m);
        if (integ > 0.2f) integ = 0.2f;
        if (integ < -0.2f) integ = -0.2f;
        i_set = (v_m > UVP_V && p_set_w <= P_MAX) ? p_set_w / v_m + integ : 0;
        int64_t t1 = esp_timer_get_time();
        if (last && k > settle_skip) {
            int64_t per = t0 - last;
            per_sum += per;
            per_sq += (double)per * per;
            if (per < per_min) per_min = per;
            if (per > per_max) per_max = per;
            ex_sum += t1 - t0;
            if (t1 - t0 > ex_max) ex_max = t1 - t0;
            double pe = v * i_act - p_set_w;
            p_err_sq += pe * pe;
            cnt++;
        }
        last = t0;
    }
    gptimer_stop(tm);
    gptimer_disable(tm);
    gptimer_del_timer(tm);
    double mean = per_sum / cnt, sd = sqrt(per_sq / cnt - mean * mean);
    printf("RESULT {\"test\":\"rt_loop_cp\",\"rate_hz\":1000,\"samples\":%d,\"p_set_w\":%.1f,\"period_mean_us\":%.2f,"
           "\"period_sd_us\":%.2f,\"period_min_us\":%lld,\"period_max_us\":%lld,\"exec_mean_us\":%.2f,\"exec_max_us\":%lld,"
           "\"p_rms_err_mw\":%.1f,\"v_end\":%.3f}\n",
           cnt, p_set_w, mean, sd, per_min, per_max, ex_sum / cnt, ex_max, 1000 * sqrt(p_err_sq / cnt), v_m);
}

// ------------------------------------------------ HPPC
#define DT 0.01f
#define I_PULSE 2.0f        // ~0.72 C for a 2.79 Ah pack
#define I_STEP 0.93f        // C/3
#define T_REST0 60.0f       // shortened from 1 h (documented)
#define T_PULSE 10.0f
#define T_REST1 40.0f

typedef struct {
    pack_t pk;
    double t;
    float v_m, i_act;
    FILE *log;
    int steps_since_yield;
} sim_t;

static void tick(sim_t *s, float iset) {
    s->i_act = s->pk.tripped ? 0 : dac_out(iset);
    float v = pack_step(&s->pk, s->i_act, DT);
    s->v_m = meas_v(v);
    s->t += DT;
    if (s->log && fmodf((float)s->t, 1.0f) < DT * 0.5f) {
        const cell_t *c = s->pk.c;
        fprintf(s->log, "%.0f,%.4f,%.4f,%.4f,%.4f,%.4f,%.4f,%d\n", s->t, s->i_act, s->v_m, c[0].soc, c[1].soc, c[2].soc,
                c[3].soc, s->pk.tripped);
    }
    if (++s->steps_since_yield >= 20000) {   // let the idle task run (task watchdog)
        s->steps_since_yield = 0;
        vTaskDelay(1);
    }
}

// hold a current for a time; returns false if the pack tripped or hit the e-load UVP. *v_at receives measured V at t_probe.
static bool hold(sim_t *s, float i, float secs, float t_probe, float *v_at) {
    int n = (int)lroundf(secs / DT), np = (int)lroundf(t_probe / DT);
    for (int k = 0; k < n; k++) {
        tick(s, i);
        if (v_at && k + 1 == np) *v_at = s->v_m;
        if (s->pk.tripped || (i > 0 && s->v_m < UVP_V)) return false;
    }
    return true;
}

void hppc_run(void) {
    static sim_t s;
    pack_init(&s.pk, 1.0f);
    s.t = 0;
    s.log = NULL;
    if (sd_mounted()) {
        s.log = fopen("/sd/HPPC.CSV", "w");
        if (s.log) fprintf(s.log, "t_s,i_a,v_meas,soc1,soc2,soc3,soc4,tripped\n");
    }
    int64_t w0 = esp_timer_get_time();
    double max_err_fast = 0, max_err_10s = 0;
    int pulses = 0;
    for (int step = 0; step < 12; step++) {
        float soc_nom = s.pk.c[0].soc;
        // rest: average the last second as the pre-pulse voltage
        if (!hold(&s, 0, T_REST0 - 1, 0, NULL)) break;
        double vs = 0;
        int nv = 0;
        for (int k = 0; k < (int)(1.0f / DT); k++) { tick(&s, 0); vs += s.v_m; nv++; }
        float v_pre = vs / nv, i_pre = 0;
        float r_fast_true = pack_r_fast_true(&s.pk), r_10s_true = pack_r_10s_true(&s.pk);
        float v_fast = 0, v_10 = 0;
        bool ok = hold(&s, I_PULSE, T_PULSE, 0.10f, &v_fast);
        v_10 = s.v_m;
        float di = s.i_act - i_pre;
        if (!ok) {
            printf("RESULT {\"test\":\"hppc_pulse\",\"step\":%d,\"soc_nom\":%.3f,\"stopped\":\"%s\",\"cell\":%d}\n", step,
                   soc_nom, s.pk.tripped ? "pack protection" : "e-load UVP", s.pk.tripped_cell + 1);
            break;
        }
        float r_fast = (v_pre - v_fast) / di, r_10 = (v_pre - v_10) / di;
        // DUT current is ~2 A; the "fast" point at 100 ms includes ~5 % of the 2 s RC, so compare it with R0 + R1 * (1 - e^-0.05)
        float r_fast_ref = r_fast_true;
        for (int c = 0; c < PACK_CELLS; c++) r_fast_ref += s.pk.c[c].r1 * (1 - expf(-0.1f / (s.pk.c[c].r1 * s.pk.c[c].c1)));
        double ef = 100.0 * (r_fast - r_fast_ref) / r_fast_ref, e10 = 100.0 * (r_10 - r_10s_true) / r_10s_true;
        if (fabs(ef) > max_err_fast) max_err_fast = fabs(ef);
        if (fabs(e10) > max_err_10s) max_err_10s = fabs(e10);
        pulses++;
        printf("RESULT {\"test\":\"hppc_pulse\",\"step\":%d,\"soc_nom\":%.3f,\"v_rest\":%.3f,\"r_100ms_mohm\":%.1f,"
               "\"r_100ms_true_mohm\":%.1f,\"r_10s_mohm\":%.1f,\"r_10s_true_mohm\":%.1f,\"err_100ms_pct\":%.2f,\"err_10s_pct\":%.2f,"
               "\"cell_v\":[%.3f,%.3f,%.3f,%.3f]}\n",
               step, soc_nom, v_pre, 1000 * r_fast, 1000 * r_fast_ref, 1000 * r_10, 1000 * r_10s_true, ef, e10,
               cell_v(&s.pk.c[0], 0), cell_v(&s.pk.c[1], 0), cell_v(&s.pk.c[2], 0), cell_v(&s.pk.c[3], 0));
        if (!hold(&s, 0, T_REST1, 0, NULL)) break;
        // discharge 10 % of the healthy-cell capacity at C/3
        if (!hold(&s, I_STEP, 0.10f * 2.79f * 3600 / I_STEP, 0, NULL)) {
            printf("RESULT {\"test\":\"hppc_step\",\"step\":%d,\"stopped\":\"%s\",\"cell\":%d,\"t_s\":%.0f}\n", step,
                   s.pk.tripped ? "pack protection" : "e-load UVP", s.pk.tripped_cell + 1, s.t);
            break;
        }
    }
    if (s.log) fclose(s.log);
    double wall = (esp_timer_get_time() - w0) / 1e6;
    const cell_t *c = s.pk.c;
    printf("RESULT {\"test\":\"hppc_summary\",\"pulses\":%d,\"sim_s\":%.0f,\"wall_s\":%.2f,\"speedup\":%.0f,"
           "\"max_err_100ms_pct\":%.2f,\"max_err_10s_pct\":%.2f,\"stopped_by_cell\":%d,\"soc_at_stop\":[%.3f,%.3f,%.3f,%.3f],"
           "\"logged_to_sd\":%s}\n",
           pulses, s.t, wall, s.t / wall, max_err_fast, max_err_10s, s.pk.tripped_cell + 1, c[0].soc, c[1].soc, c[2].soc,
           c[3].soc, s.log ? "true" : "false");
}
