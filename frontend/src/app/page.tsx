"use client";

import Companion from "@/components/companion/Companion";
import Link from "next/link";
import { useEffect } from "react";

const API_URL = process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://127.0.0.1:8000";

const capabilities = [
  { number: "01", title: "Documents", copy: "Understand documents and turn their details into useful next steps.", mark: "↗" },
  { number: "02", title: "Gmail", copy: "Read email and shape a thoughtful draft, ready for your review.", mark: "✳" },
  { number: "03", title: "Google Calendar", copy: "See your schedule and manage the events that matter.", mark: "▦" },
  { number: "04", title: "Reminders", copy: "Keep the small promises and important dates in view.", mark: "◷" },
  { number: "05", title: "Social Drafts", copy: "Find the words for your next post. You stay in control of publishing.", mark: "⌁" },
];

const steps = [
  ["01", "Tell DoIt what you need", "Say it naturally, or type it out."],
  ["02", "DoIt understands", "Your request and context shape a useful plan."],
  ["03", "Review the action", "See what DoIt proposes before anything happens."],
  ["04", "Approve and execute", "You decide when a consequential action goes ahead."],
];

export default function LandingPage() {
  useEffect(() => {
    // Google OAuth currently returns to the site root. Hand its result to the
    // unchanged application route so its existing connection notice can run.
    if (new URLSearchParams(window.location.search).has("google_connected")) {
      window.location.replace(`/app${window.location.search}`);
    }
  }, []);

  return (
    <main className="landing-page">
      <header className="landing-nav">
        <Link className="landing-brand" href="/" aria-label="DoIt Buddy home">doit<span>.</span><small>buddy</small></Link>
        <nav aria-label="Main navigation">
          <a href="#capabilities">What DoIt can do</a>
          <a href="#how-it-works">How it works</a>
        </nav>
        <a className="landing-nav-cta" href="/app">Meet DoIt <span aria-hidden="true">↗</span></a>
      </header>

      <section className="landing-hero" aria-labelledby="landing-title">
        <div className="landing-hero-copy">
          <p className="landing-kicker"><span /> YOUR EVERYDAY PRODUCTIVITY COMPANION</p>
          <h1 id="landing-title">DoIt.<br /><em>Your AI Buddy.</em></h1>
          <p className="landing-tagline">Stop putting it off.<br /><strong>Let’s DoIt.</strong></p>
          <p className="landing-description">A companion that helps turn conversations into completed tasks, one thoughtful step at a time.</p>
          <div className="landing-actions">
            <a className="landing-button landing-button-primary" href="/app">Meet DoIt <span aria-hidden="true">↗</span></a>
            <a className="landing-button landing-button-secondary" href="#capabilities">Explore Features <span aria-hidden="true">↓</span></a>
          </div>
          <p className="landing-human-note"><span aria-hidden="true">✳</span> You’re always in the loop. consequential actions wait for your approval.</p>
        </div>

        <div className="landing-stage" aria-label="Meet the DoIt Buddy companion">
          <div className="landing-stage-halo" aria-hidden="true" />
          <div className="landing-stage-grid" aria-hidden="true" />
          <div className="landing-stage-orbit landing-stage-orbit-one" aria-hidden="true" />
          <div className="landing-stage-orbit landing-stage-orbit-two" aria-hidden="true" />
          <div className="landing-stage-caption"><span className="landing-live-dot" /> HERE WHEN YOU’RE READY</div>
          <div className="landing-companion"><Companion /></div>
          <div className="landing-spark landing-spark-one" aria-hidden="true">✳</div>
          <div className="landing-spark landing-spark-two" aria-hidden="true">✦</div>
          <div className="landing-stage-note"><span>01 / 04</span><b>One clear next step.</b></div>
          <div className="landing-float-card"><span className="landing-float-icon">↗</span><span><b>From thought</b><small>to done.</small></span><i aria-hidden="true">✦</i></div>
        </div>
        <a className="landing-scroll" href="#capabilities"><span /> SCROLL TO MEET YOUR BUDDY</a>
      </section>

      <section className="landing-capabilities" id="capabilities" aria-labelledby="capabilities-title">
        <div className="landing-section-heading">
          <p className="landing-kicker">A LITTLE HELP, RIGHT WHERE YOU NEED IT</p>
          <h2 id="capabilities-title">Make room for<br /><em>what matters.</em></h2>
          <p>One voice-first companion for the everyday things that ask for your attention.</p>
        </div>
        <div className="landing-capability-grid">
          {capabilities.map((item) => (
            <article className="landing-capability" key={item.title}>
              <div className="landing-capability-top"><span>{item.number}</span><span className="landing-capability-mark" aria-hidden="true">{item.mark}</span></div>
              <h3>{item.title}</h3>
              <p>{item.copy}</p>
              <span className="landing-capability-line" aria-hidden="true" />
            </article>
          ))}
        </div>
      </section>

      <section className="landing-process" id="how-it-works" aria-labelledby="process-title">
        <div className="landing-process-intro">
          <p className="landing-kicker">CLEAR, CALM, AND ALWAYS YOUR CALL</p>
          <h2 id="process-title">A good idea.<br /><em>A real next step.</em></h2>
          <p>DoIt helps you move from “I should” to “I did” without taking the choice out of your hands.</p>
        </div>
        <ol className="landing-steps">
          {steps.map(([number, title, copy]) => (
            <li key={number}>
              <span className="landing-step-number">{number}</span>
              <div><h3>{title}</h3><p>{copy}</p></div>
              <span className="landing-step-arrow" aria-hidden="true">↗</span>
            </li>
          ))}
        </ol>
      </section>

      <section className="landing-entry" aria-labelledby="entry-title">
        <div className="landing-entry-orb" aria-hidden="true"><span>✳</span></div>
        <div className="landing-entry-copy">
          <p className="landing-kicker">YOUR SPACE, YOUR PACE</p>
          <h2 id="entry-title">Ready when<br /><em>you are.</em></h2>
          <p>Drop into a demo, or connect Google to bring your own Gmail and Calendar into the conversation.</p>
        </div>
        <div className="landing-entry-options">
          <a className="landing-entry-card" href="/app/demo">
            <span className="landing-entry-card-icon" aria-hidden="true">◌</span>
            <span><b>Demo Mode</b><small>Explore with synthetic data, no Google sign-in.</small></span>
            <span className="landing-entry-arrow" aria-hidden="true">↗</span>
          </a>
          <a className="landing-entry-card" href={`${API_URL}/auth/google/login`}>
            <span className="landing-entry-card-icon landing-google-mark" aria-hidden="true">G</span>
            <span><b>Personal Mode</b><small>Connect your Google services.</small></span>
            <span className="landing-entry-arrow" aria-hidden="true">↗</span>
          </a>
          <p className="landing-entry-note">Google connection is handled by DoIt Buddy’s existing secure sign-in.</p>
        </div>
      </section>

      <footer className="landing-footer">
        <Link className="landing-brand" href="/" aria-label="DoIt Buddy home">doit<span>.</span><small>buddy</small></Link>
        <p>For the things you mean to do.</p>
        <a href="/app">Meet your buddy <span aria-hidden="true">↗</span></a>
      </footer>
    </main>
  );
}
