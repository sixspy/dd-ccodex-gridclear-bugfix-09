export const settlementLedgerView = `
<section class="view settlement-ledger" v-if="tab===2">
  <header class="view-head"><h2>结算流水</h2><p class="muted">草案、升正、正式入账与作废侧账；结算作废后原键禁止再挂审计补记</p></header>
  <div class="toolbar">
    <select v-model.number="selectedPeriod"><option v-for="p in periods" :key="p.id" :value="p.id">{{p.period_code}}</option></select>
    <button class="btn accent" v-if="canDispatch" @click="doPostFormal">正式结算回写</button>
    <button class="btn" v-if="canDispatch" @click="doPromote">草案升正</button>
  </div>
  <div class="ledger-summary">
    <span>正式条数 {{ formalCount }}</span>
    <span>草案条数 {{ draftCount }}</span>
    <span>累计电量 {{ totalEnergy }} MWh</span>
    <span class="void-count">作废 {{ voidCount }} 笔</span>
  </div>
  <table class="data-table stripe">
    <thead><tr><th>时段</th><th>机组</th><th>电量</th><th>电价</th><th>金额</th><th>性质</th><th>作废管控</th></tr></thead>
    <tbody>
      <tr v-for="row in filteredLedger" :key="row.id" :class="[row.entry_kind, { 'is-voided': row.voided }]">
        <td>{{ row.period_code }}</td><td>{{ row.unit_code }}</td>
        <td class="num">{{ row.energy_mwh }}</td><td class="num">{{ row.price_yuan_mwh }}</td>
        <td class="num">{{ row.amount_yuan }}</td>
        <td><span class="pill">{{ row.entry_kind }}</span></td>
        <td class="void-cell">
          <span class="pill danger" v-if="row.voided" :title="row.void_reason || '已作废'">已作废 · {{ row.voided_by }}</span>
          <button class="btn danger small" v-else-if="canDispatch && row.entry_kind==='formal'"
                  @click="doVoidSettlement(row)">作废</button>
          <span class="muted" v-else>—</span>
        </td>
      </tr>
    </tbody>
  </table>
</section>`;
