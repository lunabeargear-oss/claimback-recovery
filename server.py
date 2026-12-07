import csv
import io
import os
from datetime import datetime
from flask import Flask, jsonify, render_template_string, request
import stripe

app = Flask(__name__)

STRIPE_SECRET_KEY = os.environ.get("STRIPE_SECRET_KEY", "")
STRIPE_PRO_PRICE_ID = os.environ.get("STRIPE_PRO_PRICE_ID", "")
PUBLIC_URL = os.environ.get("PUBLIC_URL", "").rstrip("/")

HTML_PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>ClaimBack — Automated UPS/FedEx Shipping Refund &amp; Chargeback Recovery</title>
  <style>
    body { font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; margin: 0; background: #0b1220; color: #f1f5f9; }
    .container { max-width: 960px; margin: 0 auto; padding: 40px 20px; }
    .hero { text-align: center; margin-bottom: 40px; }
    .hero h1 { font-size: 2.5rem; margin-bottom: 12px; color: #38bdf8; }
    .hero p { color: #94a3b8; font-size: 1.1rem; }
    .card { background: #1e293b; border: 1px solid #334155; border-radius: 12px; padding: 24px; margin-bottom: 24px; }
    .grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(260px, 1fr)); gap: 20px; }
    button { background: #0ea5e9; color: #fff; border: none; padding: 12px 20px; border-radius: 8px; font-size: 1rem; font-weight: 600; cursor: pointer; }
    button:hover { background: #0284c7; }
    .btn-secondary { background: #10b981; }
    .btn-secondary:hover { background: #059669; }
    input[type="file"] { margin: 12px 0; color: #cbd5e1; }
    table { width: 100%; border-collapse: collapse; margin-top: 16px; font-size: 0.9rem; }
    th, td { text-align: left; padding: 10px; border-bottom: 1px solid #334155; }
    th { color: #38bdf8; }
    .badge { display: inline-block; padding: 2px 8px; border-radius: 999px; font-size: 0.75rem; background: #ef4444; color: #fff; }
  </style>
</head>
<body>
  <div class="container">
    <div class="hero">
      <h1>ClaimBack</h1>
      <p>Automated UPS &amp; FedEx Shipping Refund &amp; Chargeback Recovery — 60-Second Invoice Audit</p>
    </div>

    <div class="card">
      <h2>1. 60-Second UPS / FedEx CSV Audit</h2>
      <p>Upload your carrier invoice CSV to detect late deliveries, duplicate tracking numbers, dim-weight overcharges, and invalid surcharges.</p>
      <input type="file" id="csvFile" accept=".csv" />
      <br />
      <button onclick="runAudit()">Run 60-Second Audit</button>
      <div id="auditResult" style="margin-top: 20px;"></div>
    </div>

    <div class="grid">
      <div class="card">
        <h3>ClaimBack Pro Autopilot</h3>
        <p><strong>$199 / month</strong> — Unlimited automated UPS &amp; FedEx refund claims, dim-weight disputes, and weekly recovery reports.</p>
        <button onclick="startCheckout('pro')">Subscribe — $199/mo</button>
      </div>
      <div class="card">
        <h3>25% Recovery Split</h3>
        <p><strong>$0 upfront</strong> — Pay only 25% of recovered shipping refunds &amp; chargebacks.</p>
        <button class="btn-secondary" onclick="startCheckout('split')">Start 25% Recovery Split</button>
      </div>
    </div>
  </div>

  <script>
    async function runAudit() {
      const input = document.getElementById("csvFile");
      const out = document.getElementById("auditResult");
      if (!input.files.length) {
        out.innerHTML = "<p style='color:#f87171'>Please select a CSV file first.</p>";
        return;
      }
      const formData = new FormData();
      formData.append("file", input.files[0]);
      out.innerHTML = "<p>Auditing shipments...</p>";
      const res = await fetch("/api/audit", { method: "POST", body: formData });
      const data = await res.json();
      if (!res.ok) {
        out.innerHTML = `<p style='color:#f87171'>${data.error || "Audit failed"}</p>`;
        return;
      }
      let rows = data.flagged.map(item =>
        `<tr><td>${item.tracking_number}</td><td>${item.carrier}</td><td><span class="badge">${item.issue}</span></td><td>$${item.recoverable_amount.toFixed(2)}</td></tr>`
      ).join("");
      out.innerHTML = `
        <p><strong>Shipments Audited:</strong> ${data.total_shipments} | <strong>Flagged:</strong> ${data.flagged_count} | <strong>Est. Recoverable:</strong> $${data.total_recoverable.toFixed(2)}</p>
        <table><thead><tr><th>Tracking #</th><th>Carrier</th><th>Issue</th><th>Recoverable</th></tr></thead><tbody>${rows}</tbody></table>
      `;
    }

    async function startCheckout(plan) {
      const res = await fetch("/api/create-checkout-session", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ plan })
      });
      const data = await res.json();
      if (data.url) {
        window.location.href = data.url;
      } else {
        alert(data.error || "Unable to create Stripe Checkout session.");
      }
    }
  </script>
</body>
</html>
"""


def _parse_float(val, default=0.0):
    try:
        return float(str(val).replace("$", "").replace(",", "").strip())
    except (ValueError, TypeError):
        return default


def _parse_date(val):
    if not val:
        return None
    for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%Y/%m/%d"):
        try:
            return datetime.strptime(val.strip(), fmt)
        except ValueError:
            continue
    return None


@app.route("/", methods=["GET"])
def index():
    return render_template_string(HTML_PAGE)


@app.route("/api/health", methods=["GET"])
def health():
    return jsonify({
        "status": "ok",
        "service": "claimback-recovery",
        "stripe_configured": bool(os.environ.get("STRIPE_SECRET_KEY"))
    })


@app.route("/api/audit", methods=["POST"])
def audit_csv():
    if "file" in request.files:
        raw = request.files["file"].read().decode("utf-8", errors="replace")
    elif request.data:
        raw = request.data.decode("utf-8", errors="replace")
    else:
        return jsonify({"error": "No CSV file uploaded"}), 400

    reader = csv.DictReader(io.StringIO(raw))
    seen_tracking = set()
    flagged = []
    total_shipments = 0

    for row in reader:
        total_shipments += 1
        norm = {k.strip().lower(): (v or "").strip() for k, v in row.items() if k}
        tracking = norm.get("tracking_number") or norm.get("tracking") or f"ROW-{total_shipments}"
        carrier = norm.get("carrier") or ("UPS" if tracking.startswith("1Z") else "FedEx")
        billed = _parse_float(norm.get("billed_amount") or norm.get("charge") or norm.get("amount"), 25.0)

        # 1. Duplicate tracking number check
        if tracking in seen_tracking:
            flagged.append({
                "tracking_number": tracking,
                "carrier": carrier,
                "issue": "Duplicate Tracking Number",
                "recoverable_amount": round(billed, 2),
            })
        seen_tracking.add(tracking)

        # 2. Late delivery check
        promised = _parse_date(norm.get("promised_date") or norm.get("scheduled_date"))
        delivered = _parse_date(norm.get("delivered_date") or norm.get("actual_date"))
        status = norm.get("status", "").lower()
        if (promised and delivered and delivered > promised) or ("late" in status or "delay" in status):
            flagged.append({
                "tracking_number": tracking,
                "carrier": carrier,
                "issue": "Late Delivery (GSR Eligible)",
                "recoverable_amount": round(billed, 2),
            })

        # 3. Dim-weight overcharge check
        actual_wt = _parse_float(norm.get("actual_weight"), 0.0)
        billed_wt = _parse_float(norm.get("billed_weight") or norm.get("dim_weight"), 0.0)
        if billed_wt > actual_wt > 0:
            overcharge = _parse_float(norm.get("dim_overcharge"), round((billed_wt - actual_wt) * 1.25, 2))
            flagged.append({
                "tracking_number": tracking,
                "carrier": carrier,
                "issue": "Dim-Weight Overcharge",
                "recoverable_amount": round(max(overcharge, 5.0), 2),
            })

        # 4. Invalid surcharge check
        surcharge = _parse_float(norm.get("surcharge") or norm.get("surcharge_amount"), 0.0)
        surcharge_type = norm.get("surcharge_type", "").lower()
        if surcharge > 0 and ("invalid" in surcharge_type or "residential" in surcharge_type or "disputed" in surcharge_type or norm.get("invalid_surcharge", "").lower() in ("true", "yes", "1")):
            flagged.append({
                "tracking_number": tracking,
                "carrier": carrier,
                "issue": "Invalid Surcharge",
                "recoverable_amount": round(surcharge, 2),
            })

    total_recoverable = round(sum(item["recoverable_amount"] for item in flagged), 2)
    return jsonify({
        "total_shipments": total_shipments,
        "flagged_count": len(flagged),
        "total_recoverable": total_recoverable,
        "flagged": flagged,
    })


@app.route("/api/create-checkout-session", methods=["POST"])
def create_checkout_session():
    secret_key = os.environ.get("STRIPE_SECRET_KEY", "")
    if not secret_key:
        return jsonify({"error": "STRIPE_SECRET_KEY is not configured"}), 500

    stripe.api_key = secret_key
    base_url = os.environ.get("PUBLIC_URL", "").rstrip("/") or request.host_url.rstrip("/")
    payload = request.get_json(silent=True) or {}
    plan = payload.get("plan", "pro")

    try:
        if plan == "split":
            session = stripe.checkout.Session.create(
                mode="setup",
                payment_method_types=["card"],
                metadata={"plan": "25_percent_recovery_split"},
                success_url=f"{base_url}/?checkout=success&plan=split",
                cancel_url=f"{base_url}/?checkout=cancel",
            )
        else:
            price_id = os.environ.get("STRIPE_PRO_PRICE_ID", "")
            if price_id:
                line_items = [{"price": price_id, "quantity": 1}]
            else:
                line_items = [{
                    "price_data": {
                        "currency": "usd",
                        "product_data": {"name": "ClaimBack Pro Autopilot"},
                        "unit_amount": 19900,
                        "recurring": {"interval": "month"},
                    },
                    "quantity": 1,
                }]
            session = stripe.checkout.Session.create(
                mode="subscription",
                line_items=line_items,
                success_url=f"{base_url}/?checkout=success&plan=pro",
                cancel_url=f"{base_url}/?checkout=cancel",
            )
        return jsonify({"id": session.id, "url": session.url})
    except Exception as exc:
        return jsonify({"error": str(exc)}), 400


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port)
