"""What a job costs the organisation (paper + toner, coverage-aware) and what it is billed (price list)."""
import math
from decimal import ROUND_HALF_UP, Decimal

STANDARD_COVERAGE = 5.0      # ISO/IEC 19752: toner yields are quoted at 5 % page coverage


def D(v):
    return v if isinstance(v, Decimal) else Decimal(str(v))


def money(v, places="0.01"):
    return Decimal(v).quantize(Decimal(places), rounding=ROUND_HALF_UP)


def compute(job, printer, settings):
    """Fill impressions / sheets / cost / price / voucher_units on the job from pages, copies and options."""
    copies = max(1, int(job.copies or 1))
    pages = max(0, int(job.pages or 0))
    colour = min(pages, max(0, int(job.colour_pages or 0)))
    if printer is not None and not printer.is_colour and not printer.is_pool:
        colour = 0
    job.impressions = pages * copies
    job.colour_impressions = colour * copies
    mono_imp = job.impressions - job.colour_impressions
    job.sheets = copies * (math.ceil(pages / 2) if job.duplex else pages)
    if printer is None:
        job.cost = job.price = Decimal(0)
        job.voucher_units = Decimal(job.impressions)
        return job
    toner_factor = Decimal(1)
    if job.coverage is not None:          # heavy photos cost more toner than a memo — say so in the cost
        toner_factor = Decimal(str(min(5.0, max(0.2, float(job.coverage) / STANDARD_COVERAGE))))
    toner = (Decimal(mono_imp) * D(printer.cost_mono) + Decimal(job.colour_impressions) * D(printer.cost_colour)) * toner_factor
    job.cost = money(toner + Decimal(job.sheets) * D(settings.paper_cost), "0.001")
    price = Decimal(mono_imp) * D(printer.price_mono) + Decimal(job.colour_impressions) * D(printer.price_colour)
    if job.duplex and pages > 1 and printer.duplex_discount:
        price = price * (Decimal(100 - min(100, printer.duplex_discount)) / Decimal(100))
    job.price = money(price)
    job.voucher_units = Decimal(mono_imp + job.colour_impressions * max(1, settings.colour_units))
    return job


def voucher_need(job, voucher):
    """Amount to take from this voucher for this job (money or page units)."""
    return Decimal(job.voucher_units) if voucher.kind == "pages" else Decimal(job.price)
