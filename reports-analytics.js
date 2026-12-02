/* Siddartha — dynamic Sales Intelligence view. All values come from the API. */
(() => {
  "use strict";
  const root = document.getElementById("sales-intelligence");
  if (!root) return;
  const el = id => document.getElementById(id);
  const usd = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" });
  const integer = new Intl.NumberFormat("en-US", { maximumFractionDigits: 0 });
  const colors = ["#2866e5", "#14b8b3", "#f1b84b", "#aa84ec", "#56b786", "#ed808a"];
  let lastData = null;

  const text = (id, value) => { const node = el(id); if (node) node.textContent = value; };
  const append = (tag, parent, content, className) => {
    const node = document.createElement(tag);
    if (content !== undefined && content !== null) node.textContent = String(content);
    if (className) node.className = className;
    parent.appendChild(node);
    return node;
  };
  const formatDate = iso => new Date(`${iso}T12:00:00`).toLocaleDateString("en-US", { month: "short", day: "numeric" });
  const pct = value => value === null || value === undefined ? "N/A" : `${value > 0 ? "+" : ""}${Number(value).toFixed(1)}%`;
  const setStatus = (value, isError = false) => {
    text("si-status", value);
    el("si-status").classList.toggle("si-error", isError);
  };

  function categoryDonut(categories, netSales) {
    const positive = categories.filter(c => c.revenue > 0);
    const total = positive.reduce((sum,c) => sum + c.revenue, 0);
    const sorted = positive.slice(0,5);
    if (positive.length > 5) sorted.push({category:"Other categories", revenue:positive.slice(5).reduce((sum,c)=>sum+c.revenue,0)});
    const legend = el("si-category-legend");
    legend.replaceChildren();
    const chart = el("si-donut");
    let end = 0;
    const stops = [];
    sorted.forEach((item,index) => {
      const start = end;
      end = start + item.revenue / Math.max(0.01, total) * 100;
      stops.push(`${colors[index]} ${start.toFixed(2)}% ${end.toFixed(2)}%`);
      const row = append("li",legend);
      const dot = append("span",row,"","si-dot"); dot.style.backgroundColor = colors[index];
      append("span",row,item.category,"si-name");
      append("span",row,`${(item.revenue / total * 100).toFixed(1)}%`,"si-share");
    });
    chart.style.background = stops.length ? `conic-gradient(${stops.join(", ")})` : "#e9eff8";
    text("si-donut-total",usd.format(netSales));
    const losses = categories.filter(c => c.revenue < 0);
    text("si-category-note", losses.length
      ? `${losses.length} category/categories have negative net revenue (shown in data, excluded from donut proportions).`
      : "Shares are based on positive category net revenue; returns are included in each category total.");
  }

  function productsTable(products, sortedBy) {
    const table = el("si-products-body");
    table.replaceChildren();
    const rank = products.slice().sort((a,b) => sortedBy === "units"
      ? b.units_sold-a.units_sold || b.revenue-a.revenue
      : b.revenue-a.revenue || b.units_sold-a.units_sold);
    rank.slice(0,10).forEach(product => {
      const row = append("tr",table);
      append("td",row,product.product);
      append("td",row,product.category,"si-secondary");
      append("td",row,integer.format(product.units_sold));
      append("td",row,usd.format(product.revenue));
      append("td",row,product.revenue_share_pct === null ? "N/A" : `${product.revenue_share_pct.toFixed(1)}%`);
      const trend = append("td",row,pct(product.growth_pct));
      if (product.growth_pct !== null) trend.className = product.growth_pct >= 0 ? "si-positive" : "si-negative";
    });
  }

  function categoryTable(categories) {
    const table = el("si-category-body"); table.replaceChildren();
    categories.forEach(item => {
      const row = append("tr",table);
      append("td",row,item.category);
      append("td",row,integer.format(item.units_sold));
      append("td",row,usd.format(item.revenue));
      append("td",row,usd.format(item.previous_revenue));
      const growth = append("td",row,pct(item.growth_pct));
      if (item.growth_pct !== null) growth.className = item.growth_pct >= 0 ? "si-positive" : "si-negative";
    });
  }

  function weekdayBars(weekdays) {
    const target = el("si-weekday-bars"); target.replaceChildren();
    const limit = Math.max(1,...weekdays.map(d => Math.max(0, d.average_daily_revenue)));
    weekdays.forEach(day => {
      const row = append("div",target,null,"si-weekday-row");
      append("span",row,day.weekday,"si-weekday-name");
      const track = append("div",row,null,"si-weekday-track");
      const fill = append("span",track,null,"si-weekday-fill");
      fill.style.width = `${Math.max(0,day.average_daily_revenue)/limit*100}%`;
      append("span",row,usd.format(day.average_daily_revenue),"si-weekday-money");
    });
  }

  function render(data) {
    lastData = data;
    el("si-empty").hidden = !!data.has_data;
    el("si-content").hidden = !data.has_data;
    if (!data.has_data) {
      text("si-empty-period", `No sales found for the last ${data.period.days} days. Upload a report or try another period.`);
      return;
    }
    categoryDonut(data.category_mix, data.kpis.net_sales);
    productsTable(data.product_performance,el("si-ranking").value);
    categoryTable(data.category_mix);
    weekdayBars(data.weekday_performance);
    const slow = el("si-slow-movers"); slow.replaceChildren();
    if (!data.slow_movers.length) append("li",slow,"No products with positive net units in this period.");
    data.slow_movers.forEach(p => {
      const li = append("li", slow);
      append("span",li,p.product);
      append("small",li,`${integer.format(p.units_sold)} units`);
    });
    const insights = el("si-insights"); insights.replaceChildren();
    data.insights.forEach(item => {
      const li = append("li",insights);
      append("strong",li,item.title);
      append("span",li,item.detail);
    });
    text("si-updated",data.last_upload_at
      ? `Last upload: ${new Date(data.last_upload_at).toLocaleString()}`
      : "No successful upload timestamp available");
  }

  async function refresh() {
    const token = localStorage.getItem("token");
    if (!token) { window.location.href = "signin.html"; return; }
    const days = el("si-range").value;
    setStatus("Loading sales intelligence…");
    try {
      const result = await fetch(`/api/dashboard/analytics?days=${encodeURIComponent(days)}`, {
        headers: {Authorization: `Bearer ${token}`}, cache:"no-store"
      });
      if (result.status === 401 || result.status === 403) throw new Error("Your session no longer has access. Sign in again.");
      if (result.status === 404) throw new Error("Sales analytics will appear when the analytics backend is available.");
      if (!result.ok) throw new Error(`Analytics request failed (HTTP ${result.status}). Check that the database migration is applied.`);
      const data = await result.json();
      render(data);
      setStatus(`Showing actual CSV sales from ${formatDate(data.period.start_date)} to ${formatDate(data.period.end_date)}.`);
    } catch (error) {
      el("si-content").hidden = true;
      el("si-empty").hidden = true;
      setStatus(error.message,true);
    }
  }

  el("si-range").addEventListener("change",refresh);
  el("si-ranking")?.addEventListener("change",() => { if (lastData) productsTable(lastData.product_performance,el("si-ranking").value); });
  refresh();
})();
