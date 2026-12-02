const ViewTwistBoard = {
  emits: ["msg"],
  data() {
    return {
      board: null,
      lots: [],
      spools: [],
      form: { run_code: "", machine_id: 1, lot_id: null, target_tpi: 12, spool_ids: "", note: "" },
      readForm: { run_id: null, tpi_value: 12, tension_n: 120 },
      detail: null,
    };
  },
  computed: {
    selectedLot() {
      return (this.lots || []).find((l) => l.id === Number(this.form.lot_id)) || null;
    },
    // 唯一可开跑口径：选定配组且该配组锁定戳为已锁；工段长签不得顶替锁定主键
    openAllowed() {
      const lot = this.selectedLot;
      return !!lot && !!lot.locked;
    },
  },
  async mounted() {
    await this.reload();
  },
  methods: {
    async reload() {
      try {
        this.board = (await RopeApi.twistBoard()).data;
        this.lots = (await RopeApi.yarnLots()).items || [];
        this.spools = (await RopeApi.spools()).items || [];
      } catch (e) {
        this.$emit("msg", e.message);
      }
    },
    async openRun() {
      // 前置硬闸：未锁定配组上的机次号视作脏影，禁止发正式开机次请求
      const lot = this.selectedLot;
      if (!lot) {
        this.$emit("msg", "请先选定纱锭配组");
        return;
      }
      if (!lot.locked) {
        this.$emit("msg", "纱锭批未锁定，禁止开捻绳机次（未锁机次号视作脏影）");
        return;
      }
      try {
        const spool_ids = String(this.form.spool_ids)
          .split(",")
          .map((x) => Number(x.trim()))
          .filter(Boolean);
        await RopeApi.openRun({
          run_code: this.form.run_code,
          machine_id: Number(this.form.machine_id),
          lot_id: Number(this.form.lot_id),
          target_tpi: Number(this.form.target_tpi),
          spool_ids,
          note: this.form.note,
        });
        this.$emit("msg", "机次已开");
        await this.reload();
      } catch (e) {
        this.$emit("msg", e.message);
      }
    },
    async addReading() {
      try {
        await RopeApi.addReading(Number(this.readForm.run_id), {
          tpi_value: Number(this.readForm.tpi_value),
          tension_n: Number(this.readForm.tension_n),
        });
        this.$emit("msg", "读数已记");
        await this.showDetail(Number(this.readForm.run_id));
      } catch (e) {
        this.$emit("msg", e.message);
      }
    },
    async closeRun(id) {
      try {
        await RopeApi.closeRun(id);
        this.$emit("msg", "机次已结批");
        await this.reload();
      } catch (e) {
        this.$emit("msg", e.message);
      }
    },
    async showDetail(id) {
      try {
        this.detail = (await RopeApi.twistDetail(id)).data;
        this.readForm.run_id = id;
      } catch (e) {
        this.$emit("msg", e.message);
      }
    },
  },
  template: `
  <div>
    <div class="panel" v-if="board">
      <h2>捻绳机次</h2>
      <div class="grid">
        <div class="stat"><div class="k">运转中</div><div class="v">{{ board.open_runs }}</div></div>
        <div class="stat"><div class="k">已结批</div><div class="v">{{ board.closed_runs }}</div></div>
      </div>
      <div class="row" style="margin-top:10px">
        <label>机次号<input v-model="form.run_code"/></label>
        <label>设备
          <select v-model.number="form.machine_id">
            <option v-for="m in board.machines" :key="m.id" :value="m.id">{{ m.machine_code }}</option>
          </select>
        </label>
        <label>纱锭批
          <select v-model="form.lot_id">
            <option :value="null">选择</option>
            <option v-for="l in lots" :key="l.id" :value="l.id">{{ l.lot_code }}{{ l.locked?'（已锁）':'（未锁·禁开机次）' }}</option>
          </select>
        </label>
        <label>目标捻度<input type="number" step="0.1" v-model.number="form.target_tpi"/></label>
        <label>纱锭ID逗号分隔<input v-model="form.spool_ids" placeholder="1,2"/></label>
        <button class="btn" :disabled="!openAllowed" :title="openAllowed?'':'未锁定配组禁止开捻绳机次'" @click="openRun">开机次</button>
      </div>
      <table>
        <thead><tr><th>机次</th><th>设备</th><th>批</th><th>目标捻</th><th>状态</th><th></th></tr></thead>
        <tbody>
          <tr v-for="r in board.recent" :key="r.id">
            <td>{{ r.run_code }}</td><td>{{ r.machine_id }}</td><td>{{ r.lot_id }}</td>
            <td>{{ r.target_tpi }}</td><td>{{ r.status }}</td>
            <td>
              <button class="btn secondary" @click="showDetail(r.id)">详情</button>
              <button class="btn warn" v-if="!r.closed" @click="closeRun(r.id)">结批</button>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
    <div class="panel" v-if="detail">
      <h2>机次详情 · 均捻 {{ detail.avg_tpi }}</h2>
      <div class="row">
        <label>机次ID<input v-model.number="readForm.run_id"/></label>
        <label>捻度<input type="number" step="0.1" v-model.number="readForm.tpi_value"/></label>
        <label>张力N<input type="number" v-model.number="readForm.tension_n"/></label>
        <button class="btn" @click="addReading">记读数</button>
      </div>
      <table>
        <thead><tr><th>序</th><th>捻度</th><th>张力</th><th>来源</th><th>时间</th></tr></thead>
        <tbody>
          <tr v-for="x in detail.readings" :key="x.id">
            <td>{{ x.seq }}</td><td>{{ x.tpi_value }}</td><td>{{ x.tension_n }}</td><td>{{ x.source }}</td><td>{{ x.captured_at }}</td>
          </tr>
        </tbody>
      </table>
    </div>
  </div>`,
};
