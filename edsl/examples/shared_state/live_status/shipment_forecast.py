"""Elicit a pooled forecast for an operations team's weekly service level."""

from .firefly import forecast_survey


def build_survey(*, state_id="shipment-forecast"):
    return forecast_survey(
        "Of all orders promised for delivery next week, what fraction will arrive by the "
        "promised date? The last three weeks finished at 82%, 91%, and 87%. Distribute "
        "your probability across the ten possible ranges. Your forecast curve will "
        "appear without a name alongside the group average.",
        title="Share of next week's orders arriving on time",
        machine_name="ShipmentServiceForecast",
        state_id=state_id,
    )
