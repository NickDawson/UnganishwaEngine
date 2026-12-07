const dashboardTooltip = document.getElementById('dashboard-tooltip')
const trafficDays = Array.from(document.querySelectorAll('[data-traffic-day]'))
const countryNames = typeof Intl.DisplayNames === 'function'
  ? new Intl.DisplayNames(['en'], { type: 'region', fallback: 'code' })
  : null
let selectedDay = trafficDays.find((button) => button.getAttribute('aria-pressed') === 'true')
let activeDetail
let pinned = false

if (countryNames) {
  for (const label of document.querySelectorAll('[data-country-code]')) {
    const code = label.dataset.countryCode
    if (/^[A-Z]{2}$/.test(code)) label.textContent = countryNames.of(code)
  }
}

function selectTrafficDay(button) {
  if (button === selectedDay) return
  if (selectedDay) {
    selectedDay.setAttribute('aria-pressed', 'false')
    document.getElementById(selectedDay.dataset.trafficDay).hidden = true
  }
  selectedDay = button
  button.setAttribute('aria-pressed', 'true')
  document.getElementById(button.dataset.trafficDay).hidden = false
}

for (const button of trafficDays) {
  button.addEventListener('pointerenter', (event) => {
    if (event.pointerType === 'mouse') selectTrafficDay(button)
  })
  button.addEventListener('focus', () => selectTrafficDay(button))
  button.addEventListener('click', () => selectTrafficDay(button))
}

function closeDetail() {
  activeDetail?.setAttribute('aria-expanded', 'false')
  dashboardTooltip.hidden = true
  activeDetail = undefined
  pinned = false
}

function positionDetail() {
  if (!activeDetail) return
  const target = activeDetail.getBoundingClientRect()
  const tooltip = dashboardTooltip.getBoundingClientRect()
  const gap = 8
  const left = target.left + (target.width - tooltip.width) / 2
  const above = target.top - tooltip.height - gap
  dashboardTooltip.style.left = `${Math.max(gap, Math.min(left, window.innerWidth - tooltip.width - gap))}px`
  dashboardTooltip.style.top = `${Math.max(gap, Math.min(above >= gap ? above : target.bottom + gap,
    window.innerHeight - tooltip.height - gap))}px`
}

function showDetail(target, keepOpen = false) {
  const content = document.getElementById(target.dataset.dashboardDetail)
  if (!content) return
  closeDetail()
  activeDetail = target
  pinned = keepOpen
  dashboardTooltip.replaceChildren(content.content.cloneNode(true))
  dashboardTooltip.hidden = false
  target.setAttribute('aria-expanded', 'true')
  positionDetail()
}

for (const button of document.querySelectorAll('[data-dashboard-detail]')) {
  button.addEventListener('pointerenter', (event) => {
    if (event.pointerType === 'mouse' && !pinned) showDetail(button)
  })
  button.addEventListener('pointerleave', () => {
    if (activeDetail === button && !pinned && !button.matches(':focus-visible')) closeDetail()
  })
  button.addEventListener('focus', () => {
    if (button.matches(':focus-visible')) showDetail(button)
  })
  button.addEventListener('blur', () => {
    if (activeDetail === button && !pinned) closeDetail()
  })
  button.addEventListener('click', () => {
    if (activeDetail === button && pinned) closeDetail()
    else showDetail(button, true)
  })
}

document.addEventListener('pointerdown', (event) => {
  if (activeDetail && !activeDetail.contains(event.target) && !dashboardTooltip.contains(event.target)) closeDetail()
})
document.addEventListener('keydown', (event) => {
  if (event.key === 'Escape') closeDetail()
})
window.addEventListener('resize', positionDetail)
window.addEventListener('scroll', positionDetail, { passive: true })
