from pathlib import Path
from typing import List, Optional

import yaml
from pydantic import BaseModel, Field


def _load_yaml_configs() -> dict:
    """Load config.yaml with optional docker override."""

    base_config = {}
    override_config = {}

    base_path = Path(__file__).parent.parent / "config.yaml"
    if base_path.exists():
        with open(base_path, "r") as f:
            base_config = yaml.safe_load(f) or {}

    docker_path = Path("/alpyca/config.yaml")
    if docker_path.exists():
        with open(docker_path, "r") as f:
            override_config = yaml.safe_load(f) or {}

    def deep_merge(base: dict, override: dict) -> dict:
        result = base.copy()
        for key, value in override.items():
            if key in result and isinstance(result[key], dict) and isinstance(value, dict):
                result[key] = deep_merge(result[key], value)
            else:
                result[key] = value
        return result

    return deep_merge(base_config, override_config)


class DeviceConfig(BaseModel):
    """Configuration for a single Astromechanics Canon EF focuser."""

    entity: str = Field(default="Focuser")
    device_number: int = Field(default=0)
    port: str = Field(default="/dev/ttyUSB0")
    baud: int = Field(default=38400)
    timeout: float = Field(default=2.0)
    # The Astromechanics encoder count resets on every power cycle. We
    # slam the close-stop on connect by commanding a move to this large-
    # negative position; the lens drives against its physical close stop
    # and we adopt that count as ASCOM Position 0. Default matches POCS.
    zero_position: int = Field(default=-25000)
    # Seconds to wait after the calibration M command so the lens reaches
    # the close-stop before we accept the next request. The protocol has
    # no completion ack, so this is a fudge factor.
    calibration_settle: float = Field(default=10.0)
    calibrate_on_connect: bool = Field(default=True)
    # Send `A00#` on connect to fully open the iris (also initializes the
    # aperture motor). Recommended for astronomy use.
    open_aperture_on_connect: bool = Field(default=True)


class ServerConfig(BaseModel):
    host: str = Field(default="0.0.0.0")
    port: int = Field(default=5000)


class Config(BaseModel):
    entity: str = Field(default="astromechanics")
    server: ServerConfig = Field(default_factory=ServerConfig)
    log_level: str = Field(default="INFO")
    devices: List[DeviceConfig] = Field(default_factory=list)

    @classmethod
    def load(cls) -> "Config":
        return cls(**_load_yaml_configs())

    def get_device(self, device_number: int) -> Optional[DeviceConfig]:
        for device in self.devices:
            if device.device_number == device_number:
                return device
        return None


config = Config.load()
