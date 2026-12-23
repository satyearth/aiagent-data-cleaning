---
name: "Data cleaner"
description: "A conversational workspace for reviewing changes to local data."
colors:
  ink: "#171715"
  paper: "#F7F6F2"
  rail: "#F0EFEB"
  surface: "#FFFFFF"
  muted: "#65635D"
  line: "#DEDDD7"
  ink-dark: "#F7F7F4"
  charcoal: "#121310"
  rail-dark: "#181915"
  surface-dark: "#1C1D19"
  muted-dark: "#AAA99F"
  line-dark: "#34352F"
  risk: "#984008"
  risk-dark: "#FFAB6A"
  success: "#006749"
  success-dark: "#72E0AE"
  error: "#AD2031"
  error-dark: "#FFAFB9"
typography:
  welcome:
    fontSize: "32px"
    fontWeight: 700
    lineHeight: 1.18
    letterSpacing: "-0.035em"
  section:
    fontSize: "19px"
    fontWeight: 650
    letterSpacing: "-0.025em"
  file:
    fontSize: "16px"
    fontWeight: 600
  answer:
    fontSize: "15px"
    lineHeight: 1.55
  body:
    fontFamily: "'Segoe UI', system-ui, sans-serif"
    fontSize: "14px"
    fontWeight: 400
    lineHeight: 1.55
  caption:
    fontSize: "13px"
rounded:
  control: "8px"
  dialog: "12px"
  composer: "14px"
spacing:
  compact: "4px"
  inset: "8px"
  plan: "12px"
  conversation: "14px"
  section: "16px"
  indent: "24px"
components:
  button-primary:
    backgroundColor: "{colors.ink}"
    textColor: "{colors.surface}"
    rounded: "{rounded.control}"
  button-provider:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.ink}"
    rounded: "{rounded.control}"
    padding: "6px 12px"
  button-prompt:
    textColor: "{colors.ink}"
    padding: "8px 12px"
    rounded: "{rounded.control}"
  current-chat:
    textColor: "{colors.ink}"
    rounded: "{rounded.control}"
    padding: "8px 12px"
  composer:
    backgroundColor: "{colors.surface}"
    rounded: "{rounded.composer}"
  review-step:
    textColor: "{colors.ink}"
    typography: "{typography.body}"
  comparison-cell:
    backgroundColor: "{colors.surface}"
    padding: "4px 12px"
---

# Design System: Data cleaner

## Overview

**Reviewing a cleaning plan**

A quiet conversation leaves room for an analyst to compare counts and decide what to change. The file and version stay above the discussion. Each proposed step pairs a choice with its likely effect.

Warm paper and charcoal carry the same hierarchy. The strongest contrast belongs to the next decision.

- One centered composer
- A compact rail for recent chats
- Ruled steps and aligned figures

## Colors

Ink doubles as the primary action fill. Pair it with white lettering on paper and near-black lettering on charcoal. Switch the rail, surface, line and muted text together using the corresponding dark tokens. Selection adds a 7% wash of ink.

Muted text marks low risk. Orange marks higher risk, green confirms application and red flags errors or removal. Blue is available for links and data.

**Risk labels.** Write the risk level beside the affected count so analysts can assess it without relying on color.

## Typography

Use the Streamlit body stack throughout, with tabular numerals for counts. Reserve the largest heading for the opening question. A section heading introduces the plan, the file name uses semibold text and captions explain consequences. Keep answers within 74ch and right-aligned requests within 70ch.

## Layout

Center the conversation and bottom composer within 840px. The opening question and upload area share a narrower 736px column. Tighten the vertical gap from 14px to 12px during plan review.

At widths up to 720px, reduce the opening question to 28px, wrap impact below the step and remove the 24px indent from its explanation. At heights up to 610px, leave just 12px above the welcome area.

## Elevation & Depth

Separate surfaces with tone and 1px rules. Keep the upload area and dialogs free of shadows.

## Shapes

Controls and active chats share 8px corners. Dialogs use 12px and the composer uses 14px. A request has a tighter 4px lower-right corner.

## Components

- **Navigation.** Left-align recent chats and retain full contrast on the current chat. Put settings at the foot of the rail and the provider selector beside the file controls.
- **Composer.** Keep upload available while the initial prompt is disabled. After attachment, anchor the active composer below the thread. Darken or lighten its border to match ink on focus.
- **Actions.** Use a solid primary button for review or approval, a bordered provider button and quiet text actions for prompts and rejection. Give keyboard focus a 2px ink outline on buttons.
- **Review.** Start each row with a checkbox and operation. Place an available edit control beside the impact. Show the consequence below until skipped.
- **Comparison.** Left-align measure names, right-align counts and emphasize the signed change. Use an em dash for unchanged counts. Follow the table with the undo limit and decision buttons.

## Do's and Don'ts

### Do

- **Do** keep the file, version and proposed impact in the same conversation.
- **Do** replace approval with a fresh preview action after an edit.

### Don't

- **Don't** expose sample cells by default.
- **Don't** use colored fills for routine actions or turn individual steps into raised cards.
