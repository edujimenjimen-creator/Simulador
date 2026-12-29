            Adelanto
          </span>

          <span style="background:#fdeaea;padding:4px 8px;">
            Retraso
          </span>

          <span style="color:#d00000;font-weight:bold;">
            ✏️ Manual
          </span>

          <span>
            Automático
          </span>

        </div>
        """, unsafe_allow_html=True)


# ==========================================================
# RESUMEN
# ==========================================================

st.divider()

col_a, col_b = st.columns(2)

col_a.metric(
    "Productividad",
    f"{productividad:,} picks/h"
)

col_b.metric(
    "Días de planificación",
    (fecha_final - fecha_inicio).days + 1
)

st.caption(
    "La fecha de planificación y la fecha de servicio son "
    "independientes. Cada servicio termina al llegar a cero picks "
    "y entonces comienza el siguiente servicio introducido. "
    "El almacén permanece cerrado desde el sábado a las 22:00 "
    "hasta el domingo a las 22:00."
)
