(function () {
  const fmt = (n) => (typeof n === "number" ? n.toFixed(2) + " cN" : "—");

  window.ShiftDigest = {
    data() {
      return { board: null, cuts: [], err: "", shiftKey: "current", estInput: {}, msg: "" };
    },
    methods: {
      async load() {
        try {
          const [b, p] = await Promise.all([YarnApi.shiftBoard(), YarnApi.pendingCuts()]);
          this.board = b;
          this.cuts = p.items || [];
        } catch (e) {
          this.err = e.message;
        }
      },
      sideLabel(side) {
        return side === "left" ? "左路" : "右路";
      },
      cellValue(cell) {
        if (!cell) return "空读";
        if (cell.formal) return fmt(cell.formal.reading_cn);
        if (cell.estimate) return fmt(cell.estimate.estimate_cn);
        return "空读";
      },
      cellTag(cell) {
        if (!cell) return { text: "无实读", cls: "badge badge-blank" };
        if (cell.formal) return { text: "实测", cls: "badge badge-ok" };
        return { text: cell.estimate ? cell.estimate.label : "估算", cls: "badge badge-est" };
      },
      cellTime(cell) {
        // 只有正式实测才带采样时刻；估算/空读不得冒充时刻
        return cell && cell.formal ? cell.formal.captured_at : "";
      },
      async saveEstimate(row) {
        const key = row.lot_id + ":" + row.creel_side;
        const raw = this.estInput[key];
        if (raw === undefined || raw === "" || isNaN(parseFloat(raw))) {
          this.err = "请填一个估算数";
          return;
        }
        this.err = "";
        this.msg = "";
        try {
          const res = await YarnApi.postShiftEnd({
            lot_id: row.lot_id,
            creel_side: row.creel_side,
            reading_cn: parseFloat(raw),
            shift_estimate: true,
            shift_key: this.shiftKey,
          });
          this.msg = "已写入影子估读条（非实测），正式班末栏未改";
          // 返回体里若出现“实测”字样说明后端把估算当成了实测，直接把错误亮出来
          if (res && res.label && res.label.indexOf("实测") !== -1) {
            this.err = "后端把估算标成了实测，拒绝展示";
            return;
          }
          await this.load();
        } catch (e) {
          this.err = e.message;
        }
      },
    },
    mounted() {
      this.load();
    },
    template: `
      <div class="panel">
        <div class="panel-head">班次摘要与裁切口</div>
        <p class="err" v-if="err" style="padding:0 16px">{{ err }}</p>
        <p style="padding:0 16px;color:var(--ok)" v-if="msg">{{ msg }}</p>
        <div class="detail-grid" v-if="board">
          <div>
            <h3>在制概况</h3>
            <div class="kv" v-for="(cnt, st) in board.digest.by_status" :key="st">
              <span class="k">{{ st }}</span><span>{{ cnt }} 批</span>
            </div>
            <p>含水偏高 {{ board.digest.moist_high }} 批 · 色牢待回 {{ board.digest.colorfast_wait }} 批</p>
            <h3 style="margin-top:18px">班末张力栏</h3>
            <div class="table-wrap" style="padding:0">
              <table class="data">
                <thead>
                  <tr><th>纱批</th><th>侧别</th><th>班末数</th><th>标签</th><th>实读采样时刻</th><th>影子估读</th></tr>
                </thead>
                <tbody>
                  <tr v-for="row in board.shift_end_rows" :key="row.lot_id + row.creel_side">
                    <td>{{ row.lot_id }}</td>
                    <td>{{ sideLabel(row.creel_side) }}</td>
                    <td>
                      {{ cellValue({ formal: row.formal, estimate: row.estimate }) }}
                    </td>
                    <td>
                      <span :class="cellTag({ formal: row.formal, estimate: row.estimate }).cls">
                        {{ cellTag({ formal: row.formal, estimate: row.estimate }).text }}
                      </span>
                    </td>
                    <td>{{ cellTime({ formal: row.formal }) || "—" }}</td>
                    <td>
                      <div v-if="row.estimate" class="est-strip">
                        <span class="badge badge-est">{{ row.estimate.label }}</span>
                        <span>{{ fmt(row.estimate.estimate_cn) }}</span>
                        <span class="lot-meta">· {{ row.estimate.state }}</span>
                      </div>
                      <div v-else class="est-none" style="display:flex;gap:6px">
                        <input v-model="estInput[row.lot_id + ':' + row.creel_side]" placeholder="填估算" style="width:90px;padding:4px 6px;border-radius:6px;border:1px solid var(--cream-200)" />
                        <button class="btn" style="padding:6px 10px;background:var(--cream-200)" @click="saveEstimate(row)">存影子</button>
                      </div>
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
          </div>
          <div>
            <h3>待实现裁切（{{ cuts.length }}）</h3>
            <ul style="font-size:0.85rem;max-height:360px;overflow:auto;padding-left:18px">
              <li v-for="c in cuts" :key="c.id">{{ c.label }}</li>
            </ul>
          </div>
        </div>
      </div>
    `,
  };
})();
