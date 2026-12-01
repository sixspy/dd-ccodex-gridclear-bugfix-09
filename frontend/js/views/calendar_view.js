export const calendarView = `
<section class="view calendar" v-if="tab===5">
  <header class="view-head"><h2>交易日历</h2><p class="muted">竞价日与申报截止</p></header>
  <motion-card v-for="d in marketDays" :key="d.id" class="day-card" :label="d.trade_date" :value="d.market_status"/>
  <h3>交割时段</h3>
  <div class="period-timeline">
    <div v-for="p in periods" :key="p.id" class="period-chip">
      <strong>{{ p.period_code }}</strong>
      <span>{{ p.hour_start }}–{{ p.hour_end }}</span>
      <span class="demand">{{ p.demand_mwh }} MWh</span>
      <span class="gate" :class="p.gate_state">{{ p.gate_state }}</span>
    </div>
  </div>
</section>`;