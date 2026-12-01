export const auditView = `
<section class="view audit" v-if="tab===9">
  <header class="view-head"><h2>操作审计</h2><p class="muted">关闸、出清、封存与结算留痕</p></header>
  <ul class="audit-feed">
    <li v-for="a in auditRows" :key="a.id">
      <time>{{ a.created_at }}</time>
      <strong>{{ a.actor }}</strong>
      <span>{{ a.action }}</span>
      <code>{{ a.target }}</code>
    </li>
  </ul>
</section>`;