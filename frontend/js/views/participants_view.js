export const participantsView = `
<section class="view participants" v-if="tab===7">
  <header class="view-head"><h2>市场主体</h2><p class="muted">发电、购电与在册状态</p></header>
  <table class="data-table">
    <thead><tr><th>编码</th><th>名称</th><th>类别</th><th>状态</th></tr></thead>
    <tbody>
      <tr v-for="p in participantRows" :key="p.id">
        <td>{{ p.participant_key }}</td><td>{{ p.participant_name }}</td>
        <td><span class="pill cat">{{ p.category }}</span></td><td>{{ p.status }}</td>
      </tr>
    </tbody>
  </table>
</section>`;