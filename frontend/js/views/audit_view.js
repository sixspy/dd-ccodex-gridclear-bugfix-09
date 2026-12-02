export const auditView = `
<section class="view audit" v-if="tab===9">
  <header class="view-head">
    <h2>操作审计</h2>
    <p class="muted">关闸、出清、封存、结算作废与审计补记留痕；作废结算键上的补记一律判为失效，不得显示成有效</p>
  </header>

  <div class="supplement-panel card-box">
    <h3>审计补记</h3>
    <form class="inline-form" v-if="canDispatch" @submit.prevent="doAddSupplement">
      <input v-model="supplementForm.settlement_key" placeholder="结算键 settlement:&lt;流水id&gt;（与流水ID二选一）"/>
      <input v-model.number="supplementForm.entry_id" type="number" min="1" placeholder="结算流水ID"/>
      <input v-model="supplementForm.note" placeholder="补记说明（必填）"/>
      <button class="btn accent">提交补记</button>
    </form>
    <p class="muted" v-else>只读账号可查看补记台账；审计补记写口须出清调度身份。</p>
    <table class="data-table stripe">
      <thead><tr><th>时间</th><th>结算键</th><th>补记内容</th><th>提交人</th><th>判定状态</th></tr></thead>
      <tbody>
        <tr v-for="s in supplementRows" :key="s.id" :class="{ 'voided-row': s.display_state==='voided_blocked' }">
          <td>{{ s.created_at }}</td>
          <td><code>{{ s.settlement_key }}</code></td>
          <td class="supplement-note">{{ s.note }}</td>
          <td>{{ s.created_by }}</td>
          <td>
            <span class="pill danger" v-if="s.display_state==='voided_blocked'" :title="'作废侧账：' + (s.void_reason || '')">作废键·禁挂失效</span>
            <span class="pill ok" v-else>有效</span>
          </td>
        </tr>
        <tr v-if="!supplementRows.length"><td colspan="5" class="muted">暂无审计补记</td></tr>
      </tbody>
    </table>
  </div>

  <h3>操作日志</h3>
  <ul class="audit-feed">
    <li v-for="a in auditRows" :key="a.id" :class="{ 'voided-log': a.display_state==='voided_blocked' }">
      <time>{{ a.created_at }}</time>
      <strong>{{ a.actor }}</strong>
      <span>{{ a.action }}</span>
      <code>{{ a.target }}</code>
      <span class="pill danger" v-if="a.display_state==='voided_blocked'">作废键补记·假通拦截</span>
    </li>
  </ul>
</section>`;
