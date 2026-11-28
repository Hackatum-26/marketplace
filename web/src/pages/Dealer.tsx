import { t } from "../i18n";

export function DealerPage() {
  return (
    <section className="panel">
      <h2>{t("nav.dealer")}</h2>
      <p className="muted">{t("dealer.coming_soon")}</p>
    </section>
  );
}
