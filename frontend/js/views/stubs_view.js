export const stubsView = `
<section class="view stubs" v-if="tab===8">
  <header class="view-head"><h2>外部桥接空桩</h2><p class="muted">SCADA 表计与 CIM 拓扑尚未接入</p></header>
  <div class="stub-panels">
    <article class="stub-card">
      <h3>SCADA 表计桥</h3>
      <p>拉取现场表计数据将用于偏差校核，当前返回 501。</p>
      <button class="btn" v-if="canDispatch" @click="tryScada">试拉表计</button>
      <p class="err" v-if="stubErr">{{ stubErr }}</p>
    </article>
    <article class="stub-card">
      <h3>CIM 拓扑桥</h3>
      <p>电网节点与断面阻塞模型同步留空，查询返回 501。</p>
      <button class="btn" v-if="canDispatch" @click="tryCim">查询拓扑</button>
    </article>
  </div>
</section>`;