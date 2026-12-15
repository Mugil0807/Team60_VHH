import React, { useEffect, useRef, useState } from "react";
import {
  ArrowRight,
  Bot,
  CheckCircle2,
  Clock,
  Headphones,
  Package,
  RefreshCw,
  Send,
  ShieldCheck,
  Sparkles,
  User,
} from "lucide-react";

interface OrderItem {
  order_item_id: string;
  name: string;
  category: string;
  unit_price: string;
  qty: number;
  refunded_amount: string;
  in_stock: boolean;
  is_opened: boolean;
}

interface OrderSummary {
  order_id: string;
  created_at: string;
  total_paid: string;
  shipment_status: string | null;
  promised_by: string | null;
  delivered_at: string | null;
  items: OrderItem[];
}

interface SampleCustomer {
  customer_id: string;
  tier: string;
  region: string;
  order_id: string | null;
}

interface Decision {
  action?: string;
  amount?: string;
  escalate?: boolean;
  order_id?: string | null;
  reason?: string;
}

interface ChatMessage {
  id: string;
  role: "user" | "agent" | "error";
  text: string;
  time: string;
  outcomeLabel?: string;
  outcomeTone?: "success" | "warn" | "danger" | "info";
}

interface TimelineStep {
  id: string;
  title: string;
  detail: string;
  time: string;
}

function makeConvId(): string {
  return "sup-" + Math.random().toString(36).slice(2, 10);
}

function friendlyOutcome(d: Decision): {
  label: string;
  tone: "success" | "warn" | "danger" | "info";
} {
  switch (d.action) {
    case "REFUND":
    case "PARTIAL_REFUND":
      return d.escalate
        ? { label: "Pending Approval", tone: "warn" }
        : { label: "Refund Issued", tone: "success" };
    case "REPLACE":
      return { label: "Replacement Arranged", tone: "success" };
    case "UPDATE_ADDRESS":
      return { label: "Address Updated", tone: "success" };
    case "DENY":
      return { label: "Not Eligible", tone: "danger" };
    case "ESCALATE":
      return { label: "Specialist Assigned", tone: "warn" };
    case "ASK":
      return { label: "Details Needed", tone: "info" };
    case "INFO":
      return { label: "Order Update", tone: "info" };
    default:
      return { label: "In Progress", tone: "info" };
  }
}

function toneClasses(tone?: "success" | "warn" | "danger" | "info"): string {
  if (tone === "success") return "bg-emerald-500/15 text-emerald-300 border-emerald-500/30";
  if (tone === "warn") return "bg-amber-500/15 text-amber-300 border-amber-500/30";
  if (tone === "danger") return "bg-rose-500/15 text-rose-300 border-rose-500/30";
  return "bg-sky-500/15 text-sky-300 border-sky-500/30";
}

function shipmentLabel(status?: string | null): string {
  if (!status) return "Processing";
  return status.replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
}

function shipmentStyle(status?: string | null): string {
  if (status === "delivered") return "bg-emerald-500/15 text-emerald-300 border-emerald-500/30";
  if (status === "lost") return "bg-rose-500/15 text-rose-300 border-rose-500/30";
  if (status === "created" || status === "packed") return "bg-sky-500/15 text-sky-300 border-sky-500/30";
  return "bg-slate-800 text-slate-300 border-slate-700";
}

export default function App() {
  const [samples, setSamples] = useState<SampleCustomer[]>([]);
  const [customerId, setCustomerId] = useState("C1000001");
  const [orders, setOrders] = useState<OrderSummary[]>([]);
  const [selectedOrderId, setSelectedOrderId] = useState("");
  const [loadingOrders, setLoadingOrders] = useState(false);

  const [conversationId, setConversationId] = useState(makeConvId);
  const [messages, setMessages] = useState<ChatMessage[]>([
    {
      id: "welcome",
      role: "agent",
      text: "Hi there! I'm your StoreCare Support Assistant. Select an order on the left or tell me how I can help with a return, refund, replacement, or delivery update.",
      time: new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }),
    },
  ]);
  const [input, setInput] = useState("");
  const [sending, setSending] = useState(false);
  const [decision, setDecision] = useState<Decision>({});
  const [timeline, setTimeline] = useState<TimelineStep[]>([]);

  const endRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, sending]);

  async function loadOrders(cid: string) {
    if (!cid.trim()) return;
    setLoadingOrders(true);
    try {
      const res = await fetch(`/v1/customers/${encodeURIComponent(cid.trim())}/orders`);
      if (res.ok) {
        const data: OrderSummary[] = await res.json();
        setOrders(data);
        setSelectedOrderId(data[0]?.order_id || "");
      } else {
        setOrders([]);
      }
    } catch {
      setOrders([]);
    } finally {
      setLoadingOrders(false);
    }
  }

  async function loadSamples() {
    try {
      const rows: SampleCustomer[] = await fetch("/v1/customers/sample").then((r) => r.json());
      setSamples(rows);
      if (rows.length > 0) {
        setCustomerId(rows[0].customer_id);
        await loadOrders(rows[0].customer_id);
      }
    } catch {
      // ignore
    }
  }

  useEffect(() => {
    loadSamples();
  }, []);

  function startNewChat(nextCustomer?: string) {
    const newCid = makeConvId();
    setConversationId(newCid);
    setMessages([
      {
        id: "init-" + Date.now(),
        role: "agent",
        text: `Started a fresh support session${nextCustomer ? ` for ${nextCustomer}` : ""}. How can I help you today?`,
        time: new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }),
      },
    ]);
    setDecision({});
    setTimeline([]);
  }

  async function handleSend(e: React.FormEvent) {
    e.preventDefault();
    const text = input.trim();
    if (!text || sending) return;

    const now = new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
    setMessages((prev) => [...prev, { id: "u-" + Date.now(), role: "user", text, time: now }]);
    setInput("");
    setSending(true);

    try {
      const res = await fetch(`/v1/conversations/${encodeURIComponent(conversationId)}/messages`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ customer_id: customerId.trim(), message: text }),
      });
      const data = await res.json();
      const t = new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });

      if (!res.ok) {
        setMessages((prev) => [
          ...prev,
          {
            id: "e-" + Date.now(),
            role: "error",
            text: "We couldn't process that request right now. Please verify your customer ID and try again.",
            time: t,
          },
        ]);
      } else {
        const d: Decision = data.decision || {};
        const outcome = friendlyOutcome(d);
        setDecision(d);
        setMessages((prev) => [
          ...prev,
          {
            id: "a-" + Date.now(),
            role: "agent",
            text: data.reply,
            time: t,
            outcomeLabel: outcome.label,
            outcomeTone: outcome.tone,
          },
        ]);
        setTimeline((prev) => [
          {
            id: "step-" + Date.now(),
            title: outcome.label,
            detail: d.order_id ? `Order ${d.order_id}` : "Account inquiry",
            time: t,
          },
          ...prev,
        ]);
      }
    } catch {
      setMessages((prev) => [
        ...prev,
        {
          id: "e-" + Date.now(),
          role: "error",
          text: "Connection interrupted. Please try sending your message again.",
          time: now,
        },
      ]);
    } finally {
      setSending(false);
    }
  }

  const targetOrder = selectedOrderId || "your order";
  const quickPrompts = [
    { label: "Track Order", text: `Where is my order ${targetOrder}?` },
    { label: "Request Refund", text: `I would like a refund for order ${targetOrder}` },
    { label: "Damaged / Wrong Item", text: `My item in order ${targetOrder} arrived damaged, please replace it` },
    { label: "Late Delivery", text: `Order ${targetOrder} arrived late, am I eligible for compensation?` },
    { label: "Change Address", text: `Please update the delivery address for order ${targetOrder}` },
    { label: "Speak to Specialist", text: "I would like to speak to a human specialist" },
  ];

  const currentOutcome = decision.action ? friendlyOutcome(decision) : null;

  return (
    <div className="flex h-screen flex-col bg-[#070b14] text-slate-100">
      {/* Top Bar */}
      <header className="flex items-center justify-between border-b border-slate-800/80 bg-slate-900/70 px-6 py-3.5 backdrop-blur-md">
        <div className="flex items-center gap-3">
          <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-gradient-to-br from-indigo-500 via-blue-500 to-cyan-500 shadow-lg shadow-blue-500/20">
            <Headphones className="h-5 w-5 text-white" />
          </div>
          <div>
            <h1 className="text-sm font-semibold tracking-tight text-white">StoreCare Support</h1>
            <p className="text-xs text-slate-400">24/7 Instant Order &amp; Returns Resolution</p>
          </div>
        </div>

        <div className="flex items-center gap-3">
          <span className="inline-flex items-center gap-1.5 rounded-full border border-emerald-500/30 bg-emerald-500/10 px-3 py-1 text-xs font-medium text-emerald-300">
            <span className="h-2 w-2 rounded-full bg-emerald-400 animate-pulse" />
            Support Online
          </span>
          <button
            onClick={() => startNewChat(customerId)}
            className="inline-flex items-center gap-1.5 rounded-xl border border-slate-700 bg-slate-800/90 px-3.5 py-1.5 text-xs font-medium text-slate-200 transition hover:border-blue-500 hover:bg-slate-800"
          >
            <RefreshCw className="h-3.5 w-3.5" /> New Conversation
          </button>
        </div>
      </header>

      {/* Main 3-Pane App */}
      <div className="grid min-h-0 flex-1 grid-cols-1 lg:grid-cols-[320px_1fr_320px]">
        {/* Left: Account & Orders */}
        <aside className="flex min-h-0 flex-col border-r border-slate-800/80 bg-slate-900/40">
          <div className="border-b border-slate-800/80 px-5 py-3.5">
            <h2 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
              Customer Account
            </h2>
          </div>

          <div className="flex-1 space-y-4 overflow-y-auto p-5">
            <div>
              <label className="mb-1.5 block text-xs font-medium text-slate-400">
                Select Customer
              </label>
              <select
                value={customerId}
                onChange={(e) => {
                  const val = e.target.value;
                  setCustomerId(val);
                  startNewChat(val);
                  loadOrders(val);
                }}
                className="w-full rounded-xl border border-slate-700/80 bg-slate-800/80 px-3 py-2 text-xs text-slate-100 transition focus:border-blue-500 focus:outline-none"
              >
                {samples.map((s) => (
                  <option key={s.customer_id} value={s.customer_id}>
                    {s.customer_id} · {s.tier.toUpperCase()} ({s.region})
                  </option>
                ))}
              </select>
            </div>

            <div>
              <label className="mb-1.5 block text-xs font-medium text-slate-400">
                Or Enter Customer ID
              </label>
              <div className="flex gap-2">
                <input
                  value={customerId}
                  onChange={(e) => setCustomerId(e.target.value)}
                  placeholder="C1000001"
                  className="flex-1 rounded-xl border border-slate-700/80 bg-slate-800/80 px-3 py-2 text-xs text-slate-100 transition focus:border-blue-500 focus:outline-none"
                />
                <button
                  onClick={() => loadOrders(customerId)}
                  className="rounded-xl border border-slate-700 bg-slate-800 px-3 py-2 text-xs font-medium text-slate-200 transition hover:border-blue-500"
                >
                  Load
                </button>
              </div>
            </div>

            <div>
              <div className="mb-2.5 flex items-center justify-between">
                <span className="text-xs font-medium text-slate-400">Your Orders</span>
                <span className="text-[11px] text-slate-500">{orders.length} recent</span>
              </div>

              {loadingOrders ? (
                <div className="space-y-2">
                  {[1, 2, 3].map((n) => (
                    <div key={n} className="h-16 animate-pulse rounded-xl bg-slate-800/60" />
                  ))}
                </div>
              ) : orders.length === 0 ? (
                <p className="rounded-xl border border-slate-800 bg-slate-900/50 p-3 text-xs text-slate-500">
                  No orders found for this customer.
                </p>
              ) : (
                <div className="space-y-2.5">
                  {orders.map((o) => {
                    const active = o.order_id === selectedOrderId;
                    return (
                      <button
                        key={o.order_id}
                        type="button"
                        onClick={() => setSelectedOrderId(o.order_id)}
                        className={`group w-full rounded-xl border p-3 text-left transition-all duration-150 ${
                          active
                            ? "border-blue-500/80 bg-blue-500/10 shadow-sm shadow-blue-500/10"
                            : "border-slate-800 bg-slate-800/40 hover:border-slate-600 hover:bg-slate-800/70"
                        }`}
                      >
                        <div className="flex items-center justify-between text-xs font-semibold">
                          <span className="inline-flex items-center gap-1.5 text-slate-100">
                            <Package className={`h-3.5 w-3.5 ${active ? "text-blue-400" : "text-slate-400"}`} />
                            {o.order_id}
                          </span>
                          <span className={`rounded-full border px-2 py-0.5 text-[10px] font-medium ${shipmentStyle(o.shipment_status)}`}>
                            {shipmentLabel(o.shipment_status)}
                          </span>
                        </div>
                        <div className="mt-1.5 flex items-center justify-between text-[11px] text-slate-400">
                          <span className="truncate pr-2">
                            {o.items?.map((it) => it.name).join(", ") || "Order items"}
                          </span>
                          <span className="shrink-0 font-semibold text-slate-200">₹{o.total_paid}</span>
                        </div>
                      </button>
                    );
                  })}
                </div>
              )}
            </div>
          </div>
        </aside>

        {/* Center: Smooth Chat */}
        <main className="flex min-h-0 flex-col bg-[#070b14]">
          <div className="flex items-center justify-between border-b border-slate-800/80 bg-slate-900/30 px-6 py-3">
            <div className="flex items-center gap-2 text-xs text-slate-300">
              <Sparkles className="h-4 w-4 text-blue-400" />
              <span className="font-medium">Live Support Chat</span>
              {selectedOrderId && (
                <span className="rounded-full border border-slate-700 bg-slate-800/80 px-2.5 py-0.5 text-[11px] text-slate-300">
                  Selected: {selectedOrderId}
                </span>
              )}
            </div>
            <span className="inline-flex items-center gap-1 text-[11px] text-slate-500">
              <ShieldCheck className="h-3.5 w-3.5 text-emerald-400" />
              Verified Account
            </span>
          </div>

          <div className="flex-1 space-y-5 overflow-y-auto px-6 py-5">
            {messages.map((m) => (
              <div
                key={m.id}
                className={`flex gap-3 ${m.role === "user" ? "justify-end" : "justify-start"}`}
              >
                {m.role !== "user" && (
                  <div className="mt-1 flex h-8 w-8 shrink-0 items-center justify-center rounded-full border border-slate-700 bg-slate-800 shadow-sm">
                    <Bot className="h-4 w-4 text-blue-400" />
                  </div>
                )}

                <div className={`max-w-[76%] space-y-1.5 ${m.role === "user" ? "items-end text-right" : ""}`}>
                  <div className="flex items-center gap-2 text-[11px] text-slate-500">
                    <span>{m.role === "user" ? "You" : "StoreCare Assistant"}</span>
                    <span>· {m.time}</span>
                    {m.outcomeLabel && (
                      <span className={`rounded-full border px-2 py-0.5 text-[10px] font-semibold ${toneClasses(m.outcomeTone)}`}>
                        {m.outcomeLabel}
                      </span>
                    )}
                  </div>
                  <div
                    className={`rounded-2xl px-4 py-3 text-sm leading-relaxed shadow-sm whitespace-pre-wrap ${
                      m.role === "user"
                        ? "rounded-br-sm bg-gradient-to-br from-blue-600 to-indigo-600 text-white"
                        : m.role === "error"
                        ? "border border-rose-500/30 bg-rose-500/10 text-rose-200"
                        : "rounded-bl-sm border border-slate-800 bg-slate-900/90 text-slate-100"
                    }`}
                  >
                    {m.text}
                  </div>
                </div>

                {m.role === "user" && (
                  <div className="mt-1 flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-blue-600 text-white shadow-sm">
                    <User className="h-4 w-4" />
                  </div>
                )}
              </div>
            ))}

            {sending && (
              <div className="flex items-center gap-3 text-xs text-slate-400">
                <div className="flex h-8 w-8 items-center justify-center rounded-full border border-slate-800 bg-slate-900">
                  <Bot className="h-4 w-4 animate-pulse text-blue-400" />
                </div>
                <div className="rounded-2xl border border-slate-800 bg-slate-900/80 px-4 py-2.5">
                  Checking your order and policy eligibility...
                </div>
              </div>
            )}
            <div ref={endRef} />
          </div>

          <div className="flex flex-wrap gap-2 border-t border-slate-800/80 bg-slate-900/40 px-5 py-3">
            {quickPrompts.map((p) => (
              <button
                key={p.label}
                type="button"
                onClick={() => setInput(p.text)}
                className="inline-flex items-center gap-1 rounded-full border border-slate-700/80 bg-slate-800/70 px-3 py-1 text-xs text-slate-300 transition hover:border-blue-500 hover:bg-slate-800 hover:text-white"
              >
                {p.label} <ArrowRight className="h-3 w-3 opacity-60" />
              </button>
            ))}
          </div>

          <form onSubmit={handleSend} className="flex gap-3 border-t border-slate-800/80 bg-slate-900/70 px-5 py-3.5">
            <input
              value={input}
              onChange={(e) => setInput(e.target.value)}
              placeholder="Write a message about your order..."
              className="flex-1 rounded-xl border border-slate-700/80 bg-slate-800/90 px-4 py-2.5 text-sm text-slate-100 placeholder-slate-500 transition focus:border-blue-500 focus:outline-none"
            />
            <button
              type="submit"
              disabled={sending || !input.trim()}
              className="inline-flex items-center gap-2 rounded-xl bg-blue-600 px-5 py-2.5 text-sm font-semibold text-white shadow-lg shadow-blue-600/20 transition hover:bg-blue-500 disabled:opacity-40"
            >
              Send <Send className="h-4 w-4" />
            </button>
          </form>
        </main>

        {/* Right: Clean Customer Resolution Summary */}
        <aside className="flex min-h-0 flex-col border-l border-slate-800/80 bg-slate-900/40">
          <div className="border-b border-slate-800/80 px-5 py-3.5">
            <h2 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
              Resolution Status
            </h2>
          </div>

          <div className="flex-1 space-y-5 overflow-y-auto p-5">
            <div className="rounded-2xl border border-slate-800 bg-slate-900/80 p-4">
              <div className="flex items-center justify-between">
                <span className="text-xs text-slate-400">Current Outcome</span>
                {currentOutcome ? (
                  <span className={`rounded-full border px-2.5 py-0.5 text-[11px] font-semibold ${toneClasses(currentOutcome.tone)}`}>
                    {currentOutcome.label}
                  </span>
                ) : (
                  <span className="text-xs text-slate-500">Awaiting request</span>
                )}
              </div>

              <div className="mt-4 grid grid-cols-2 gap-3 border-t border-slate-800 pt-4 text-xs">
                <div>
                  <p className="text-slate-500">Order Reference</p>
                  <p className="mt-0.5 font-semibold text-slate-200">{decision.order_id || selectedOrderId || "—"}</p>
                </div>
                <div>
                  <p className="text-slate-500">Refund / Credit</p>
                  <p className="mt-0.5 font-semibold text-slate-200">
                    {decision.amount && decision.amount !== "0.00" ? `₹${decision.amount}` : "—"}
                  </p>
                </div>
              </div>

              {decision.reason && (
                <div className="mt-3 border-t border-slate-800 pt-3 text-xs leading-relaxed text-slate-400">
                  {decision.reason}
                </div>
              )}
            </div>

            <div>
              <h3 className="mb-3 text-xs font-semibold uppercase tracking-wider text-slate-400">
                Session Activity
              </h3>
              {timeline.length === 0 ? (
                <div className="flex items-center gap-2 rounded-xl border border-slate-800/80 bg-slate-900/40 p-3.5 text-xs text-slate-500">
                  <Clock className="h-4 w-4 shrink-0" />
                  Updates will appear here as we resolve your request.
                </div>
              ) : (
                <div className="space-y-2.5">
                  {timeline.map((step) => (
                    <div
                      key={step.id}
                      className="flex items-start gap-2.5 rounded-xl border border-slate-800/80 bg-slate-900/60 p-3 text-xs"
                    >
                      <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-emerald-400" />
                      <div className="min-w-0 flex-1">
                        <div className="flex items-center justify-between font-medium text-slate-200">
                          <span>{step.title}</span>
                          <span className="text-[10px] text-slate-500">{step.time}</span>
                        </div>
                        <p className="mt-0.5 text-[11px] text-slate-400">{step.detail}</p>
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>
        </aside>
      </div>
    </div>
  );
}
