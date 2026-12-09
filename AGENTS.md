**AGENTS.md**  
**Qué es este repositorio**  
Este repositorio es el proyecto para el **hackathon de AI Robotix**. El reto consiste en  
   
 construir un sistema de IA que revise artículos científicos: lee cada paper junto con sus  
   
 datos, suplementos y código (cuando exista), comprueba si la evidencia sostiene las  
   
 afirmaciones principales y produce un *dossier* de revisión por paper donde cada hallazgo  
   
 señala su fuente exacta (paper ID, sección, página, figura, tabla, fichero y línea).  
Es una competición **individual**. El entregable es un repositorio público con el código,  
   
 su documentación (cómo funciona y qué modelos/APIs usa, con tiempo y coste estimados), un  
   
 fallo documentado del sistema y un vídeo explicativo.  
**Dónde está la información de la competición**  
Todo lo relativo a la competición (reglas, descripción general, colección de datos y  
   
 entregables) vive en **`docs/competition/`**. Antes de implementar o tomar decisiones de  
   
 diseño, **lee primero esa carpeta**:  
- `docs/competition/overview.md` — descripción del problema y qué debe hacer el sistema.  
- `docs/competition/rules.md` — reglas oficiales (participación, plazos, qué datos y  
   
 modelos se pueden usar, integridad, claves de API, etc.).  
- `docs/competition/data.md` — formato de la colección de papers y sus carpetas.  
- `docs/competition/deliverables.md` — qué se entrega y cómo.  
No dupliques esas reglas en otro sitio: **`docs/competition/` es la fuente de verdad**.  
   
 Si algo de lo que hagas entra en conflicto con esas reglas, avisa antes de continuar.  
EGM artifact directory: .ai  
**Otros puntos de contexto**  
- `docs/design/` — diseño o cambios realizados mediante egm para contextualizar el proyecto
- `openspec/` — flujo spec-driven (specs y cambios) configurado en `openspec/config.yaml`;  
 
 la configuración y los comandos `opsx-*` están en `.opencode/`.  

## Estructura de ramas

`main <- features <- <rama-cualquiera>`

`<rama-cualquiera>` la crea cada usuario o agente al empezar una feature.

## Reglas

- Se permite push directo a `main` y `features` (proyecto individual). Usa Pull Request cuando haya revisión externa o más de una persona implicada.
- Nomenclatura de commits: Conventional Commits (`feat:`, `fix:`, `docs:`, `refactor:`, `test:`, `chore:`), con asunto en imperativo y sin punto final.
- Todo agente trabaja en un **git worktree** propio (`git worktree add`), uno por rama de feature, en lugar de hacer checkout en el árbol principal. Así varias features avanzan en paralelo sin pisarse; al integrar la feature (mergeada) se elimina su worktree (`git worktree remove`). Los worktrees no se commitean: viven fuera del repo o en una ruta ignorada.

