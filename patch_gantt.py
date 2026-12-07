from pathlib import Path

p = Path("/home/runner/workspace/topmount_simulator/app/pages/06_gantt_preview.py")
lines = p.read_text(encoding="utf-8").splitlines()
header = "\n".join(lines[:27])

body = '''
with st.container(border=True):
    zoom_key = f"gantt_zoom_{id_scenario}"
    st.session_state.setdefault(zoom_key, 1.0)
    c1, c2, c3, c4 = st.columns([1, 1, 1, 3])
    if c1.button("Acercar (+)"):
        st.session_state[zoom_key] = max(0.2, round(st.session_state[zoom_key] * 0.75, 3))
    if c2.button("Alejar (-)"):
        st.session_state[zoom_key] = min(10.0, round(st.session_state[zoom_key] * 1.35, 3))
    if c3.button("Autoajustar"):
        st.session_state[zoom_key] = 1.0
    show_horizon = c4.checkbox("Mostrar límite total", value=False)

    x_max = max(max_bar_hr * 1.05, 1.0) * st.session_state[zoom_key]
    if show_horizon:
        x_max = max(x_max, available_hours * 1.02)

    days_vis = max(1, math.ceil(x_max / hours_per_day))
    day_boundaries = [
        d * hours_per_day
        for d in range(1, days_vis + 1)
        if d * hours_per_day <= x_max
    ]
    day_df = pd.DataFrame({"b_hr": day_boundaries})

    x_scale = alt.Scale(domain=[0, x_max], clamp=False)
    zoom_pan = alt.selection_interval(bind="scales", encodings=["x"])

    bars = (
        alt.Chart(schedule_df)
        .mark_bar(stroke="black", strokeWidth=0.6)
        .encode(
            x=alt.X(
                "start_hr:Q",
                scale=x_scale,
                axis=alt.Axis(title="Tiempo Acumulado (Horas)", orient="bottom"),
            ),
            x2="end_hr:Q",
            y=alt.Y("line_id:N", title="Línea"),
            color=alt.Color("product_id:N", title="Modelo"),
            tooltip=[
                "sequence_order",
                "line_id",
                "product_id",
                "quantity",
                "uph",
                "start_hr",
                "end_hr",
                "day_span",
            ],
        )
        .add_params(zoom_pan)
    )

    day_rules = (
        alt.Chart(day_df)
        .mark_rule(color="#888888", strokeDash=[3, 3], opacity=0.7)
        .encode(
            x=alt.X(
                "b_hr:Q",
                scale=x_scale,
                axis=alt.Axis(
                    title="Calendario (Fin de Día)",
                    orient="top",
                    values=day_boundaries,
                    labelExpr=f"'Día ' + round(datum.value / {hours_per_day})",
                    tickSize=4,
                    labelPadding=4,
                ),
            )
        )
    )

    layers = [day_rules, bars]
    if show_horizon:
        layers.append(
            alt.Chart(pd.DataFrame({"h": [available_hours]}))
            .mark_rule(color="red", strokeDash=[5, 5], size=2)
            .encode(x=alt.X("h:Q", scale=x_scale))
        )

    chart = (
        alt.layer(*layers)
        .resolve_scale(x="shared")
        .properties(height=320)
        .configure_view(stroke="#666666", strokeWidth=1.2)
    )

    st.altair_chart(chart, use_container_width=True)

st.dataframe(schedule_df, use_container_width=True, hide_index=True)
'''

p.write_text(header + "\n" + body.strip() + "\n", encoding="utf-8")
print("PATCH_GANTT_OK")
