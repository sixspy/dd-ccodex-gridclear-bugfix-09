export const unitsView = `
<section class="view units" v-if="tab===6">
  <header class="view-head"><h2>发电机组</h2><p class="muted">额定、最小出力与并网节点</p></header>
  <div class="unit-cards">
    <article v-for="u in units" :key="u.id" class="unit-card" :data-fuel="u.fuel_type">
      <h3>{{ u.unit_name }} <code>{{ u.unit_code }}</code></h3>
      <dl>
        <motion-card label="燃料" :value="u.fuel_type"/>
        <motion-card label="额定MW" :value="u.rated_mw"/>
        <motion-card label="最小MW" :value="u.min_output_mw"/>
        <motion-card label="节点" :value="u.grid_node"/>
        <motion-card label="所属" :value="u.owner_name || u.owner_key"/>
      </dl>
    </article>
  </div>
</section>`;