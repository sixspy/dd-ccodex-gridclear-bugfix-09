export const congestionView = `
<section class="view congestion" v-if="tab===3">
  <header class="view-head"><h2>阻塞锁</h2><p class="muted">断面越限处置与入账互锁</p></header>
  <table class="data-table">
    <thead><tr><th>交易日</th><th>时段</th><th>状态</th><th>锁定人</th><th>操作</th></tr></thead>
    <tbody>
      <tr v-for="row in congestionRows" :key="row.period_id">
        <td>{{ row.trade_date }}</td><td>{{ row.period_code }}</td>
        <td><span class="pill locked">已锁定</span></td>
        <td>{{ row.locked_by || '—' }}</td>
        <td><button class="btn sm" v-if="canDispatch && !row.locked" @click="lockRow(row.period_id)">锁定</button></td>
      </tr>
    </tbody>
  </table>
  <p class="hint">正式偏差考核须先完成阻塞锁定，否则整笔拒写。</p>
</section>`;