---
layout: page
title: Editions & Pricing
permalink: /pricing/
nav_order: 1.5
---
# 💳 Editions & Pricing
<hr>

**Disk Direct** is open-source software (`Apache-2.0`) that you can self-host completely free forever. For individuals and teams who want zero-maintenance remote access, pre-tuned local AI workflows, or instant managed cloud GPU hours without renting a VPS or configuring Docker, we offer straightforward commercial plans below.

> **Merchant of Record & Guarantee:** All paid orders are processed securely by **Paddle.com** (Merchant of Record), handling card, Apple Pay, Google Pay, SEPA, and VAT invoicing automatically, backed by our **[14-Day Refund Policy](/refund/)**.
{: .note }

---

## Plans Overview

| Edition | Price | What's Included | Action |
| :--- | :--- | :--- | :--- |
| **Community / Self-Hosted** | **$0** (forever) | Full open-source P2P storage node (Linux, macOS, Windows, OpenWrt), local RAG, WebSSH, App Proxy, and self-hosted Gateway v2 via Docker or Cloudflare Workers. | [GitHub Source](https://github.com/alexeyvolkoff/direct){: .btn } [Self-Hosting Guide](/selfhosting/){: .btn } |
| **Disk Direct Pro (Zero-VPS Relay)** | **$9 / month** | High-availability managed signaling & TURN relay connecting your phone and laptop straight to your home PC or NAS without renting a VPS, configuring Docker, or opening firewall ports. Cancel anytime. | <a href="#paddle-checkout" class="btn btn-primary" data-paddle-plan="pro_relay">Subscribe via Paddle ($9/mo)</a> |
| **Turnkey AI Studio Pack** | **$29** (one-time) | Pre-tuned production workflows for **Krea 2 BF16**, **Z-Image Turbo**, and **MiniMax-H3 Video + Audio** with **StrataRing** 12 GB VRAM optimization, **plus 3 months of Disk Direct Pro Relay included**. | <a href="#paddle-checkout" class="btn btn-primary" data-paddle-plan="studio_pack">Buy Studio Pack ($29)</a> |
| **Managed Cloud GPU Packs** | **$15** (15h) / **$29** (35h) | Instant on-demand BF16 cloud GPU hours directly inside **Imagine Direct** without registering a Vast.ai account. **Auto-pauses after 5 min idle — your hours never burn.** | <a href="#paddle-checkout" class="btn" data-paddle-plan="gpu_15h">15h ($15)</a> <a href="#paddle-checkout" class="btn" data-paddle-plan="gpu_35h">35h ($29)</a> |
| **Enterprise / GPU Cloud** | **Custom** | Dedicated private signaling & TURN relays, SSO/team DID provisioning, custom on-premise AI node deployment, and SLA support for organizations. | [Contact Sales](mailto:support@disk.direct?subject=Disk%20Direct%20Enterprise%20Inquiry){: .btn } |

---

## Frequently Asked Questions

* **Do my files ever get stored on your servers?**
  Never. Even on **Disk Direct Pro (Zero-VPS Relay)**, files stream end-to-end encrypted (`WebRTC DTLS/SCTP`) directly between your devices. The managed relay only coordinates peer discovery and encrypted NAT traversal when direct P2P cannot punch through strict corporate or mobile firewalls.
* **Can I use the iOS / Android app with Disk Direct Pro?**
  Yes. The mobile apps are completely free to download. Simply sign in with your DID or pair your node via QR code and your Pro relay entitlement activates automatically.
* **How does the 5-minute auto-pause work on Managed GPU Packs?**
  Whenever you finish a render batch and step away, our managed GPU watchdog automatically pauses the pod after **5 minutes of inactivity** and stops deducting time until you click Generate again.
* **What is the refund policy?**
  Every purchase is covered by our **[14-Day Refund Policy](/refund/)** processed through **Paddle.com**.

<div id="paddle-checkout-status" style="display:none; margin-top: 16px; padding: 12px 16px; border-radius: 8px; border: 1px solid rgba(129,140,248,0.45); background: rgba(99,102,241,0.12);"></div>

<script>
(function () {
  var statusBox = document.getElementById("paddle-checkout-status");
  var buttons = document.querySelectorAll("a[data-paddle-plan]");
  for (var i = 0; i < buttons.length; i++) {
    buttons[i].addEventListener("click", function (ev) {
      ev.preventDefault();
      var planId = this.getAttribute("data-paddle-plan");
      if (!statusBox) return;
      statusBox.style.display = "block";
      statusBox.textContent = "Opening secure Paddle checkout…";
      fetch("https://ai-agent.direct/paddle/checkout", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ plan_id: planId, source: "docs_pricing" })
      })
        .then(function (r) { return r.ok ? r.json() : null; })
        .then(function (data) {
          if (data && data.checkout_url) {
            window.open(data.checkout_url, "_blank", "noopener,noreferrer");
            statusBox.textContent = "Secure Paddle checkout opened in a new tab.";
          } else {
            statusBox.innerHTML =
              "<strong>Paddle checkout is currently in final merchant verification.</strong> " +
              "Email <a href='mailto:support@disk.direct?subject=Early%20Access%20(" + encodeURIComponent(planId) + ")'>support@disk.direct</a> " +
              "for immediate invoice activation or start free with the <a href='/selfhosting/'>Self-Hosting Guide</a>.";
          }
        })
        .catch(function () {
          statusBox.innerHTML =
            "<strong>Paddle checkout is currently in final merchant verification.</strong> " +
            "Email <a href='mailto:support@disk.direct?subject=Early%20Access%20(" + encodeURIComponent(planId) + ")'>support@disk.direct</a> " +
            "or start free with the <a href='/selfhosting/'>Self-Hosting Guide</a>.";
        });
    });
  }
})();
</script>
