"""Mesa core models expressed as portable EDSL simulation plans."""

from .alliances import alliance_formation
from .cells import conways_game_of_life, pd_grid, virus_on_network
from .civil import epstein_civil_violence
from .continuous import boid_flockers, tram_model
from .ecology import wolf_sheep
from .mobility import boltzmann_wealth_model, schelling
from .sugar import sugarscape_g1mt

MODELS = {
    f.__name__: f
    for f in (
        conways_game_of_life,
        virus_on_network,
        schelling,
        boltzmann_wealth_model,
        boid_flockers,
        sugarscape_g1mt,
        pd_grid,
        epstein_civil_violence,
        wolf_sheep,
        alliance_formation,
        tram_model,
    )
}
