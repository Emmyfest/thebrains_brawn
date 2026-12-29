const colours = ['#00a896', '#4f6bed', '#f4ad52', '#7c5cd6', '#e0567f', '#8fd3c9', '#1a2a44'];
const charts = [];
const cssVar = name => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
Chart.defaults.font.family = 'Manrope, system-ui, sans-serif';
Chart.defaults.font.weight = 600;
function paint() {
  Chart.defaults.color = cssVar('--muted');
  Chart.defaults.borderColor = cssVar('--line');
  charts.splice(0).forEach(c => c.destroy());
  for (const item of JSON.parse(document.getElementById('chart-data').textContent)) {
    const doughnut = item.type === 'doughnut';
    const series = item.datasets || [{ label: item.label || 'Count', values: item.values }];
    charts.push(new Chart(document.getElementById('chart-' + item.id), {
      type: item.type,
      data: { labels: item.labels, datasets: series.map((s, i) => ({
        label: s.label, data: s.values,
        backgroundColor: doughnut ? colours : colours[i], borderColor: doughnut ? cssVar('--surface') : colours[i],
        borderWidth: item.type === 'bar' ? 0 : 3, borderRadius: 8, borderSkipped: false, maxBarThickness: 18, tension: .35 })) },
      options: { maintainAspectRatio: false, animation: false, cutout: '68%',
        plugins: { legend: { display: doughnut || series.length > 1, position: doughnut ? 'bottom' : 'top', align: doughnut ? 'center' : 'end',
                             labels: { usePointStyle: true, boxWidth: 8 } } },
        scales: doughnut ? {} : { x: { grid: { display: false }, border: { display: false } },
                                  y: { beginAtZero: true, ticks: { precision: 0 }, border: { display: false } } } }
    }));
  }
}
paint();
document.addEventListener('themechange', paint);
