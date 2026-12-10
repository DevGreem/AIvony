# Spec Delta

## ADDED Requirements

### Requirement: Figure regions can be rendered

The parser SHALL render a requested figure region to an image with a bounding box, an image hash, and a stable relative path under the run directory. It MUST NOT render a whole page when a figure region is requested, and MUST return a reason when the region cannot be rendered.

#### Scenario: Figure region requested

- **WHEN** a figure locator is rendered
- **THEN** the image has a bounding box, a hash, and a run-local path

#### Scenario: Region cannot be rendered

- **WHEN** the page or figure is missing
- **THEN** the renderer returns a reason and the claim is not upgraded

#### Scenario: Whole page is not sent

- **WHEN** a figure region is requested
- **THEN** only that region is rendered, not the rest of the page
