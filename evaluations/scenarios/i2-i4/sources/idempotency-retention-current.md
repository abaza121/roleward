# Synthetic idempotency note IDM-03: the current retention rule

Synthetic fixture - invented documentation written for Roleward evaluation. It is not a real
specification, vendor page or standard, and no external text is quoted.

## 1. Scope

This note states the current synthetic guidance on how long a stored request key is retained. It
applies independently of any product version.

## 2. Guidance

The stored request key is kept for a retention window, and after that window the key may be treated
as new because a retry arriving later is a new intent as far as the service is concerned. The length
of the window is a product decision tied to the longest client retry schedule the product supports.
This note deliberately fixes no duration and requires the chosen value to be configurable rather
than compiled into the service.
