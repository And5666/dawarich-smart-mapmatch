/* TRACE CHANGE (see ../../../NOTICE): same card contents as upstream (name, optional address, date, time range,
   duration, all via i18n) but with Trace's own classes instead of daisyUI/Tailwind, times in the server's time zone, and
   a different duration icon, without the confirm/delete buttons, checkbox and status badge (Trace stays are not edited here: raw data never changes). */
import { formatDate, formatTime, translate } from "i18n"
import { escapeHtml } from "../utils/geojson_transformers"

import { TZ } from "/shell/config.js"

/**
 * Visit card component for rendering individual visit cards
 */
export class VisitCard {
  /**
   * Create HTML for a visit card
   * @param {Object} visit - Visit object with id, name, status, started_at, ended_at, duration (minutes), place
   * @param {Object} options - { isSelected }
   * @returns {string} HTML string
   */
  static create(visit, options = {}) {
    const { isSelected = false } = options

    const startDate = new Date(visit.started_at)
    const endDate = new Date(visit.ended_at)
    const dateStr = formatDate(startDate, { timeZone: TZ })
    const timeRange = `${formatTime(startDate, { timeZone: TZ })} - ${formatTime(endDate, { timeZone: TZ })}`

    // duration is in minutes from the backend
    const hours = Math.floor(visit.duration / 60)
    const minutes = Math.round(visit.duration % 60)
    const durationStr =
      hours > 0
        ? translate("map_info.duration_hours_minutes", { hours, minutes })
        : translate("map_info.duration_minutes", { minutes })

    const icon = (d) =>
      `<svg class="vc-ico" viewBox="0 0 24 24" aria-hidden="true"><path d="${d}"/></svg>`

    return `
      <div class="visit-card${isSelected ? " is-selected" : ""}" data-visit-id="${visit.id}" data-visit-status="${visit.status}">
        <h3 class="vc-name">${escapeHtml(visit.display_name || visit.name || visit.place?.name) || translate("visits.unnamed")}</h3>
        ${visit.place?.address ? `<p class="vc-addr" data-visit-address>${escapeHtml(visit.place.address)}</p>` : ""}
        <div class="vc-rows">
          <div class="vc-row">${icon("M8 7V3m8 4V3m-9 8h10M5 21h14a2 2 0 002-2V7a2 2 0 00-2-2H5a2 2 0 00-2 2v12a2 2 0 002 2z")}<span>${dateStr}</span></div>
          <div class="vc-row">${icon("M12 8v4l3 3m6-3a9 9 0 11-18 0 9 9 0 0118 0z")}<span>${timeRange}</span></div>
          <div class="vc-row">${icon("M6 3h12M6 21h12M7 3c0 5 5 6 5 9s-5 4-5 9M17 3c0 5-5 6-5 9s5 4 5 9")}<span>${durationStr}</span></div>
        </div>
      </div>
    `
  }
}
