"use client";

export default function TimetableGrid({ view }) {
  if (!view) return null;
  const { days, slots, sessions, title, repeater, run } = view;

  if (!days.length) {
    return (
      <div className="card">
        <h2>Weekly timetable</h2>
        <p className="hint">No working days or courses for this account.</p>
      </div>
    );
  }

  const cells = {};
  for (const s of sessions) {
    for (let slot = s.start_slot; slot < s.end_slot; slot++) {
      const key = s.day + ":" + slot;
      if (!cells[key]) cells[key] = [];
      cells[key].push({ s, first: slot === s.start_slot });
    }
  }

  return (
    <div className="card">
      <h2 className="grid-title">Weekly timetable — {title}</h2>
      <p className="grid-sub">
        <span className="pill">Run #{run.id}</span>{" "}
        <span className={"pill " + run.status}>{run.status}</span>{" "}
        {run.gaps !== null && run.gaps !== undefined ? (
          <span className="pill">{run.gaps} gap hour(s)</span>
        ) : null}{" "}
        <span className={"pill " + (run.published ? "published" : "draft")}>
          {run.published ? "published" : "draft preview"}
        </span>
      </p>
      {repeater && repeater.extra_courses && repeater.extra_courses.length > 0 && (
        <p className="grid-sub">
          Repeater {repeater.name}. Extra courses: {repeater.extra_courses.join(", ")}.
        </p>
      )}
      <div className="grid-wrap">
        <table className="grid">
          <thead>
            <tr>
              <th className="time-col">Time</th>
              {days.map((d) => (
                <th key={d}>{d}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {slots.map((slot, slotIndex) => (
              <tr key={slotIndex}>
                <td className="time-label">
                  {slot.start}–{slot.end}
                </td>
                {days.map((day) => {
                  const items = cells[day + ":" + slotIndex] || [];
                  if (!items.length) {
                    return (
                      <td key={day}>
                        <div className="break">—</div>
                      </td>
                    );
                  }
                  return (
                    <td key={day}>
                      {items.map(({ s, first }, i) => (
                        <div
                          key={i}
                          className={
                            "session " +
                            (s.kind === "lab" ? "lab " : "") +
                            (s.extra ? "extra " : "") +
                            (first ? "" : "cont")
                          }
                        >
                          <div className="course">
                            {s.course}
                            {first ? (
                              <>
                                <span className={"badge " + s.kind}>{s.kind.toUpperCase()}</span>
                                {s.extra ? <span className="badge extra">EXTRA</span> : null}
                              </>
                            ) : (
                              " (cont.)"
                            )}
                          </div>
                          {first ? (
                            <div className="meta">
                              {s.cohort} · {s.teacher} · {s.room}
                            </div>
                          ) : null}
                        </div>
                      ))}
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
